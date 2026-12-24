import glob
import logging
import os

from typing import Iterable, Iterator, Optional

import qc_collector.parsers as parsers

from qc_collector.files import write_json_atomic
from qc_collector.instrument import determine_instrument_type, sequencing_run_id_sort_key
from qc_collector.model import Config, SequencingRun

LIBRARY_QC_SUFFIX = '_library_qc.json'


def create_output_dirs(config: Config) -> None:
    """
    Create output directories if they don't exist.

    :param config: Application config.
    :type config: Config
    :return: None
    :rtype: None
    """
    output_dirs = [
        config.output_dir,
        config.output_dir / 'library-qc',
        # Add any other output dirs as needed
        # config.output_dir / 'another-output',
    ]
    for output_dir in output_dirs:
        os.makedirs(output_dir, exist_ok=True)


def scan(config: Config) -> Iterator[SequencingRun]:
    """
    Find all sequencing runs with completed analyses, in date order.

    :param config: Application config.
    :type config: Config
    :return: Sequencing runs that are ready to collect.
    :rtype: Iterator[SequencingRun]
    """
    logging.info({"event_type": "scan_start"})

    with os.scandir(config.analysis_by_run_dir) as entries:
        subdirs = sorted(entries, key=lambda entry: sequencing_run_id_sort_key(entry.name))

    for subdir in subdirs:
        sequencing_run_id = subdir.name
        analysis_directory = config.analysis_by_run_dir / sequencing_run_id
        instrument_type = determine_instrument_type(sequencing_run_id)

        # Adjust this path as necessary to match the file that your pipeline
        # (or the automation around it) writes when an analysis is complete.
        analysis_complete_path = analysis_directory / 'analysis_complete.json'

        conditions_checked = {
            "is_directory": subdir.is_dir(),
            "matches_sequencing_run_id_format": instrument_type is not None,
            "not_excluded": sequencing_run_id not in config.excluded_sequencing_runs,
            "ready_to_collect": analysis_complete_path.exists(),
        }

        if all(conditions_checked.values()):
            logging.info({
                "event_type": "analysis_directory_found",
                "sequencing_run_id": sequencing_run_id,
                "analysis_directory_path": analysis_directory,
            })
            yield SequencingRun(
                sequencing_run_id=sequencing_run_id,
                analysis_directory=analysis_directory,
                instrument_type=instrument_type,
            )
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "analysis_directory_path": analysis_directory,
                "conditions_checked": conditions_checked,
            })


def write_sequencing_runs_file(config: Config) -> None:
    """
    Write the index of sequencing runs that the site offers.

    The index lists every sequencing run whose library QC has been collected. It's built from
    the files in the output directory, and never from what `scan` finds. So a sequencing run stays on
    the site once it's been collected, even if it's later excluded to keep scans quick, or its
    analysis directory is moved or deleted.

    Everything in the index can be determined from the sequencing run ID. If yours needs anything
    else, write it to a small summary file when each sequencing run is collected, and build
    the index from those.

    :param config: Application config.
    :type config: Config
    :return: None
    :rtype: None
    """
    records = []
    for library_qc_path in (config.output_dir / 'library-qc').glob(f"*{LIBRARY_QC_SUFFIX}"):
        sequencing_run_id = library_qc_path.name.removesuffix(LIBRARY_QC_SUFFIX)
        instrument_type = determine_instrument_type(sequencing_run_id)
        if instrument_type is None:
            logging.warning({"event_type": "unrecognized_library_qc_file", "path": library_qc_path})
            continue
        # Our QC sites expect these keys.
        records.append({'run_id': sequencing_run_id, 'sequencer_type': instrument_type.sequencer_type})
    records.sort(key=lambda record: sequencing_run_id_sort_key(record['run_id']))

    dst_file = config.output_dir / 'sequencing_runs.json'
    write_json_atomic(dst_file, records)
    logging.info({"event_type": "write_sequencing_runs_file_complete", "dst_file": dst_file, "num_sequencing_runs": len(records)})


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


def find_files(sequencing_run: SequencingRun, *pattern: str) -> list[str]:
    """
    Find files in a sequencing run's analysis directory.

    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :param pattern: Path components of a glob pattern, relative to the analysis directory.
    :type pattern: str
    :return: Sorted paths.
    :rtype: list[str]
    """
    return sorted(glob.glob(os.path.join(glob.escape(str(sequencing_run.analysis_directory)), *pattern)))


def add_fastp_metrics(library_qc_by_library_id: dict[str, dict], sequencing_run: SequencingRun) -> None:
    """
    Add fastp metrics to `library_qc_by_library_id`, creating a record for each library.

    fastp is a raw sequence QC tool that we use in many pipelines. If you don't use
    it in your analysis, replace this with whatever lists all of a
    sequencing run's libraries.

    :param library_qc_by_library_id: Library QC records, by library ID. Modified in place.
    :type library_qc_by_library_id: dict[str, dict]
    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :return: None
    :rtype: None
    """
    # You may need to adjust this glob, or add additional logic to check
    # for specific output directories.
    for fastp_path in find_files(sequencing_run, '*', '*_fastp.csv'):
        for fastp_record in parsers.parse_fastp(fastp_path):
            library_id = fastp_record['sample_id']
            library_qc = library_qc_by_library_id.setdefault(library_id, {'library_id': library_id})
            library_qc['num_bases'] = fastp_record['total_bases_before_filtering']
            # Add any other fastp metrics you want to collect


def add_quast_metrics(library_qc_by_library_id: dict[str, dict], sequencing_run: SequencingRun) -> None:
    """
    Add QUAST metrics to the existing records in `library_qc_by_library_id`.

    QUAST is an assembly QC tool that we use in many pipelines. You can remove this
    if you don't use QUAST in your analysis.

    :param library_qc_by_library_id: Library QC records, by library ID. Modified in place.
    :type library_qc_by_library_id: dict[str, dict]
    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :return: None
    :rtype: None
    """
    for quast_path in find_files(sequencing_run, '*', '*_quast.csv'):
        for quast_record in parsers.parse_quast(quast_path):
            library_id = find_library_id(quast_record['assembly_id'], library_qc_by_library_id)
            if library_id is None:
                logging.warning({
                    "event_type": "assembly_library_not_found",
                    "sequencing_run_id": sequencing_run.sequencing_run_id,
                    "assembly_id": quast_record['assembly_id'],
                    "quast_path": quast_path,
                })
                continue
            library_qc = library_qc_by_library_id[library_id]
            library_qc['assembly_length'] = quast_record['total_length']
            library_qc['assembly_num_contigs'] = quast_record['num_contigs']
            library_qc['assembly_N50'] = quast_record['assembly_N50']


def collect_library_qc(config: Config, sequencing_run: SequencingRun) -> None:
    """
    Collect library QC metrics for a sequencing run.

    If the library QC for the sequencing run already exists, we don't re-generate it.
    Remove the existing library QC from the output dir to trigger re-generation.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :return: None
    :rtype: None
    """
    sequencing_run_id = sequencing_run.sequencing_run_id
    library_qc_dst_file = config.output_dir / 'library-qc' / f"{sequencing_run_id}{LIBRARY_QC_SUFFIX}"
    if library_qc_dst_file.exists():
        return

    library_qc_by_library_id = {}
    add_fastp_metrics(library_qc_by_library_id, sequencing_run)
    add_quast_metrics(library_qc_by_library_id, sequencing_run)
    # Add any other QC metric collection you'd like

    if not library_qc_by_library_id:
        # Don't write an empty file: it would stop us from collecting this
        # sequencing run's metrics on a later scan, once they're available.
        logging.warning({
            "event_type": "library_qc_not_found",
            "sequencing_run_id": sequencing_run_id,
            "analysis_directory_path": sequencing_run.analysis_directory,
        })
        return

    write_json_atomic(library_qc_dst_file, list(library_qc_by_library_id.values()))
    logging.info({
        "event_type": "write_library_qc_complete",
        "sequencing_run_id": sequencing_run_id,
        "dst_file": library_qc_dst_file,
    })


def collect_outputs(config: Config, sequencing_run: SequencingRun) -> None:
    """
    Collect QC outputs for a sequencing run.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :return: None
    :rtype: None
    """
    collect_library_qc(config, sequencing_run)
    # Add a function for each additional output file

    logging.info({
        "event_type": "collect_outputs_complete",
        "sequencing_run_id": sequencing_run.sequencing_run_id,
        "analysis_directory_path": sequencing_run.analysis_directory,
    })
