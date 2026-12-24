import csv
import logging

from typing import Callable, Optional


def convert(value: Optional[str], type_: Callable) -> Optional[object]:
    """
    Convert a CSV field with `type_` (eg. int), or return None if it's empty,
    missing or invalid.
    """
    try:
        return type_(value)
    except (TypeError, ValueError):
        return None


def parse_csv(path: str, int_fields: list[str], float_fields: list[str]) -> list[dict]:
    """
    Parse a CSV file with a header into a list of dicts, converting numeric fields.

    Numeric fields that can't be converted are set to None. If the file has no
    column at all for some of them (eg. it's from a different version of the tool),
    a warning is logged too.

    :param path: Path to CSV file
    :type path: str
    :param int_fields: Names of integer fields
    :type int_fields: list[str]
    :param float_fields: Names of float fields
    :type float_fields: list[str]
    :return: List of dicts
    :rtype: list[dict]
    """
    records = []
    with open(path, 'r', newline='') as f:
        reader = csv.DictReader(f, dialect='unix')
        columns = reader.fieldnames or []
        missing_columns = [field for field in int_fields + float_fields if field not in columns]
        if missing_columns:
            logging.warning({"event_type": "csv_columns_missing", "path": path, "missing_columns": missing_columns})
        for row in reader:
            for field in int_fields:
                row[field] = convert(row.get(field), int)
            for field in float_fields:
                row[field] = convert(row.get(field), float)
            records.append(row)

    return records


def parse_fastp(fastp_path):
    """
    Parse a fastp.csv file into a list of dicts.

    :param fastp_path: Path to fastp.csv file
    :type fastp_path: str
    :return: List of dicts
    :rtype: list
    """
    int_fields = [
        'total_reads_before_filtering',
        'total_reads_after_filtering',
        'total_bases_before_filtering',
        'total_bases_after_filtering',
        'read1_mean_length_before_filtering',
        'read1_mean_length_after_filtering',
        'read2_mean_length_before_filtering',
        'read2_mean_length_after_filtering',
        'q20_bases_before_filtering',
        'q20_bases_after_filtering',
        'q30_bases_before_filtering',
        'q30_bases_after_filtering',
        'adapter_trimmed_reads',
        'adapter_trimmed_bases',
    ]

    float_fields = [
        'q20_rate_before_filtering',
        'q20_rate_after_filtering',
        'q30_rate_before_filtering',
        'q30_rate_after_filtering',
        'gc_content_before_filtering',
        'gc_content_after_filtering',
    ]

    return parse_csv(fastp_path, int_fields, float_fields)


def parse_quast(quast_path):
    """
    Parse a quast.csv file into a list of dicts.

    :param quast_path: Path to quast.csv file
    :type quast_path: str
    :return: List of dicts
    :rtype: list
    """
    int_fields = [
        'total_length',
        'num_contigs',
        'largest_contig',
        'assembly_N50',
        'assembly_N75',
        'assembly_L50',
        'assembly_L75',
        'num_contigs_gt_0_bp',
        'num_contigs_gt_1000_bp',
        'num_contigs_gt_5000_bp',
        'num_contigs_gt_10000_bp',
        'num_contigs_gt_25000_bp',
        'num_contigs_gt_50000_bp',
        'total_length_gt_0_bp',
        'total_length_gt_1000_bp',
        'total_length_gt_5000_bp',
        'total_length_gt_10000_bp',
        'total_length_gt_25000_bp',
        'total_length_gt_50000_bp',
    ]
    float_fields = [
        'num_N_per_100_kb',
    ]

    return parse_csv(quast_path, int_fields, float_fields)
