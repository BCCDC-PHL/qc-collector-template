import glob
import logging
import os

from typing import Iterable, Iterator, Optional

import qc_collector.parsers as parsers

from qc_collector.files import write_json_atomic
from qc_collector.run_ids import get_sequencer_type, run_id_sort_key


def create_output_dirs(config: dict[str, object]) -> None:
    """
    Create output directories if they don't exist.

    :param config: Application config.
    :type config: dict[str, object]
    :return: None
    :rtype: None
    """
    base_outdir = config['output_dir']
    output_dirs = [
        base_outdir,
        os.path.join(base_outdir, 'library-qc'),
        # Add any other output dirs as needed
        # os.path.join(base_outdir, 'another-output'),
    ]
    for output_dir in output_dirs:
        os.makedirs(output_dir, exist_ok=True)


def scan(config: dict[str, object]) -> Iterator[dict[str, str]]:
    """
    Find all analysis directories with completed analyses, in date order.

    :param config: Application config.
    :type config: dict[str, object]
    :return: Analysis directories that are ready to collect. Keys: ['run_id', 'path', 'sequencer_type']
    :rtype: Iterator[dict[str, str]]
    """
    logging.info({"event_type": "scan_start"})

    with os.scandir(config['analysis_by_run_dir']) as entries:
        subdirs = sorted(entries, key=lambda entry: run_id_sort_key(entry.name))

    for subdir in subdirs:
        run_id = subdir.name
        analysis_directory_path = os.path.abspath(subdir.path)
        sequencer_type = get_sequencer_type(run_id)

        # Adjust this path as necessary to match the file that your pipeline
        # (or the automation around it) writes when an analysis is complete.
        analysis_complete_path = os.path.join(subdir.path, 'analysis_complete.json')

        conditions_checked = {
            "is_directory": subdir.is_dir(),
            "matches_recognized_run_id_format": sequencer_type is not None,
            "not_excluded": run_id not in config['excluded_runs'],
            "ready_to_collect": os.path.exists(analysis_complete_path),
        }

        if all(conditions_checked.values()):
            logging.info({
                "event_type": "analysis_directory_found",
                "sequencing_run_id": run_id,
                "analysis_directory_path": analysis_directory_path,
            })
            yield {
                "run_id": run_id,
                "path": analysis_directory_path,
                "sequencer_type": sequencer_type,
            }
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "analysis_directory_path": analysis_directory_path,
                "conditions_checked": conditions_checked,
            })


def write_runs_file(config: dict[str, object], analysis_dirs: list[dict[str, str]]) -> None:
    """
    Write the list of runs that the site offers.

    :param config: Application config.
    :type config: dict[str, object]
    :param analysis_dirs: Analysis dirs, as returned by `scan`.
    :type analysis_dirs: list[dict[str, str]]
    :return: None
    :rtype: None
    """
    runs = [
        {'run_id': analysis_dir['run_id'], 'sequencer_type': analysis_dir['sequencer_type']}
        for analysis_dir in analysis_dirs
    ]
    runs_output_file = os.path.join(config['output_dir'], 'sequencing_runs.json')
    write_json_atomic(runs_output_file, runs)
    logging.info({"event_type": "write_runs_file_complete", "runs_file": runs_output_file, "num_runs": len(runs)})


def find_library_id(assembly_id: str, library_ids: Iterable[str]) -> Optional[str]:
    """
    Find the library that an assembly was built from.

    Assembly IDs are the library ID, optionally followed by an underscore and other
    info (eg. the assembler). Library IDs may contain underscores themselves, so we
    look for the longest known library ID that fits, rather than splitting.

    :param assembly_id: Assembly ID.
    :type assembly_id: str
    :param library_ids: Known library IDs.
    :type library_ids: Iterable[str]
    :return: Library ID, or None if there's no match.
    :rtype: Optional[str]
    """
    matches = [
        library_id for library_id in library_ids
        if assembly_id == library_id or assembly_id.startswith(library_id + '_')
    ]

    return max(matches, key=len, default=None)


def find_files(analysis_dir: dict[str, str], *pattern: str) -> list[str]:
    """
    Find files in an analysis dir.

    :param analysis_dir: Analysis dir. Keys: ['run_id', 'path', 'sequencer_type']
    :type analysis_dir: dict[str, str]
    :param pattern: Path components of a glob pattern, relative to the analysis dir.
    :type pattern: str
    :return: Sorted paths.
    :rtype: list[str]
    """
    return sorted(glob.glob(os.path.join(glob.escape(analysis_dir['path']), *pattern)))


def add_fastp_metrics(library_qc_by_library_id: dict[str, dict], analysis_dir: dict[str, str]) -> None:
    """
    Add fastp metrics to `library_qc_by_library_id`, creating a record for each library.

    fastp is a raw sequence QC tool that we use in many pipelines. If you don't use
    it in your analysis, replace this with whatever lists all of a run's libraries.

    :param library_qc_by_library_id: Library QC records, by library ID. Modified in place.
    :type library_qc_by_library_id: dict[str, dict]
    :param analysis_dir: Analysis dir. Keys: ['run_id', 'path', 'sequencer_type']
    :type analysis_dir: dict[str, str]
    :return: None
    :rtype: None
    """
    # You may need to adjust this glob, or add additional logic to check
    # for specific output directories.
    for fastp_path in find_files(analysis_dir, '*', '*_fastp.csv'):
        for fastp_record in parsers.parse_fastp(fastp_path):
            library_id = fastp_record['sample_id']
            library_qc = library_qc_by_library_id.setdefault(library_id, {'library_id': library_id})
            library_qc['num_bases'] = fastp_record['total_bases_before_filtering']
            # Add any other fastp metrics you want to collect


def add_quast_metrics(library_qc_by_library_id: dict[str, dict], analysis_dir: dict[str, str]) -> None:
    """
    Add QUAST metrics to the existing records in `library_qc_by_library_id`.

    QUAST is an assembly QC tool that we use in many pipelines. You can remove this
    if you don't use QUAST in your analysis.

    :param library_qc_by_library_id: Library QC records, by library ID. Modified in place.
    :type library_qc_by_library_id: dict[str, dict]
    :param analysis_dir: Analysis dir. Keys: ['run_id', 'path', 'sequencer_type']
    :type analysis_dir: dict[str, str]
    :return: None
    :rtype: None
    """
    for quast_path in find_files(analysis_dir, '*', '*_quast.csv'):
        for quast_record in parsers.parse_quast(quast_path):
            library_id = find_library_id(quast_record['assembly_id'], library_qc_by_library_id)
            if library_id is None:
                logging.warning({
                    "event_type": "assembly_library_not_found",
                    "sequencing_run_id": analysis_dir['run_id'],
                    "assembly_id": quast_record['assembly_id'],
                    "quast_path": quast_path,
                })
                continue
            library_qc = library_qc_by_library_id[library_id]
            library_qc['assembly_length'] = quast_record['total_length']
            library_qc['assembly_num_contigs'] = quast_record['num_contigs']
            library_qc['assembly_N50'] = quast_record['assembly_N50']


def collect_library_qc(config: dict[str, object], analysis_dir: dict[str, str]) -> None:
    """
    Collect library QC metrics for a run.

    If the library QC for the run already exists, we don't re-generate it.
    Remove the existing library QC from the output dir to trigger re-generation.

    :param config: Application config.
    :type config: dict[str, object]
    :param analysis_dir: Analysis dir. Keys: ['run_id', 'path', 'sequencer_type']
    :type analysis_dir: dict[str, str]
    :return: None
    :rtype: None
    """
    run_id = analysis_dir['run_id']
    library_qc_dst_file = os.path.join(config['output_dir'], "library-qc", run_id + "_library_qc.json")
    if os.path.exists(library_qc_dst_file):
        return

    library_qc_by_library_id = {}
    add_fastp_metrics(library_qc_by_library_id, analysis_dir)
    add_quast_metrics(library_qc_by_library_id, analysis_dir)
    # Add any other QC metric collection you'd like

    if not library_qc_by_library_id:
        # Don't write an empty file: it would stop us from collecting this run's
        # metrics on a later scan, once they're available.
        logging.warning({
            "event_type": "library_qc_not_found",
            "sequencing_run_id": run_id,
            "analysis_dir_path": analysis_dir['path'],
        })
        return

    write_json_atomic(library_qc_dst_file, list(library_qc_by_library_id.values()))
    logging.info({
        "event_type": "write_library_qc_complete",
        "sequencing_run_id": run_id,
        "dst_file": library_qc_dst_file,
    })


def collect_outputs(config: dict[str, object], analysis_dir: dict[str, str]) -> None:
    """
    Collect QC outputs for a specific analysis dir.

    :param config: Application config.
    :type config: dict[str, object]
    :param analysis_dir: Analysis dir. Keys: ['run_id', 'path', 'sequencer_type']
    :type analysis_dir: dict[str, str]
    :return: None
    :rtype: None
    """
    collect_library_qc(config, analysis_dir)
    # Add a function for each additional output file

    logging.info({
        "event_type": "collect_outputs_complete",
        "sequencing_run_id": analysis_dir['run_id'],
        "analysis_dir_path": analysis_dir['path'],
    })
