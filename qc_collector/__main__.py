#!/usr/bin/env python

import argparse
import datetime
import logging
import math
import os
import signal
import sys
import threading

import qc_collector.config
import qc_collector.core as core
from qc_collector.jsonl_logging import configure_logging

DEFAULT_SCAN_INTERVAL_SECONDS = 3600.0
MAX_SCAN_INTERVAL_SECONDS = 365 * 24 * 3600.0

LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']


def install_signal_handlers() -> threading.Event:
    """
    Request a graceful shutdown on SIGINT (Ctrl-C) or SIGTERM.

    The first signal sets the returned event. The collector checks it between
    runs, and while sleeping between scans, so it never stops partway through
    collecting outputs for a run. Once a shutdown has been requested, the default
    handlers are restored, so a second signal stops the process immediately.

    :return: Event that is set when a shutdown has been requested.
    :rtype: threading.Event
    """
    stop = threading.Event()

    def request_shutdown(signum, frame):
        logging.info({"event_type": "shutdown_requested", "signal": signal.Signals(signum).name})
        stop.set()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)

    return stop


def reload_config(config_path: str, previous: dict[str, object]) -> dict[str, object]:
    """
    Reload the config file. If it can't be loaded, log an error and keep using
    the last valid config.

    :param config_path: Path to the config file.
    :type config_path: str
    :param previous: The last config that was loaded successfully.
    :type previous: dict[str, object]
    :return: The newly-loaded config, or `previous` if loading failed.
    :rtype: dict[str, object]
    """
    try:
        config = qc_collector.config.load_config(config_path)
    except Exception:
        logging.exception({"event_type": "load_config_failed", "config_file": os.path.abspath(config_path)})
        return previous

    logging.info({"event_type": "config_loaded", "config_file": os.path.abspath(config_path)})

    return config


def get_scan_interval_seconds(config: dict[str, object]) -> float:
    """
    Get the scan interval from the config, falling back to the default if it is
    missing or invalid (not a number, not positive, or too long to wait for).

    :param config: Application config.
    :type config: dict[str, object]
    :return: Number of seconds to wait between scans.
    :rtype: float
    """
    configured_interval = config.get('scan_interval_seconds', DEFAULT_SCAN_INTERVAL_SECONDS)
    try:
        scan_interval_seconds = float(configured_interval)
    except (TypeError, ValueError, OverflowError):
        scan_interval_seconds = math.nan

    # Comparisons with NaN are always false.
    if 0 < scan_interval_seconds <= MAX_SCAN_INTERVAL_SECONDS:
        return scan_interval_seconds

    logging.warning({
        "event_type": "invalid_scan_interval",
        "scan_interval_seconds": str(configured_interval),
        "default_scan_interval_seconds": DEFAULT_SCAN_INTERVAL_SECONDS,
    })

    return DEFAULT_SCAN_INTERVAL_SECONDS


def run_scan(config_path: str, config: dict[str, object], stop: threading.Event) -> dict[str, object]:
    """
    Run one complete scan: write the runs file, then collect outputs for each
    analysis dir that is ready.

    A failure while collecting outputs for one run is logged and the scan moves
    on to the next run. Any other failure propagates to the caller and ends this
    scan.

    :param config_path: Path to the config file, reloaded before each run.
    :type config_path: str
    :param config: Application config.
    :type config: dict[str, object]
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: The most recently loaded config.
    :rtype: dict[str, object]
    """
    scan_start_timestamp = datetime.datetime.now()

    core.create_output_dirs(config)

    analysis_dirs = list(core.scan(config))
    core.write_runs_file(config, analysis_dirs)

    for analysis_dir in analysis_dirs:
        if stop.is_set():
            logging.info({"event_type": "scan_interrupted"})
            return config
        # Reload before each run so that changes to the config (eg. newly-excluded
        # runs) take effect without waiting for the next scan.
        config = reload_config(config_path, config)
        if analysis_dir['run_id'] in config['excluded_runs']:
            logging.info({"event_type": "run_excluded_during_scan", "sequencing_run_id": analysis_dir['run_id']})
            continue
        try:
            core.collect_outputs(config, analysis_dir)
        except Exception:
            logging.exception({
                "event_type": "collect_outputs_failed",
                "sequencing_run_id": analysis_dir['run_id'],
                "analysis_dir_path": analysis_dir['path'],
            })

    scan_duration_seconds = (datetime.datetime.now() - scan_start_timestamp).total_seconds()
    logging.info({"event_type": "scan_complete", "scan_duration_seconds": scan_duration_seconds})

    return config


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('-c', '--config', required=True)
    parser.add_argument('--log-level', type=str.upper, choices=LOG_LEVELS, default='INFO')
    parser.add_argument('--log-file', help='Append logs to this file, rotated daily at midnight (default: log to stderr)')
    parser.add_argument('--log-retention-days', type=int, default=90, help='Number of rotated log files to keep. 0 keeps all of them (default: 90)')
    parser.add_argument('--once', action='store_true', help='Run a single scan, then exit (status 1 if the scan failed)')
    args = parser.parse_args()

    configure_logging(getattr(logging, args.log_level), args.log_file, args.log_retention_days)
    logging.debug({"event_type": "debug_logging_enabled"})

    # If the config can't be loaded at startup, there's nothing useful we can do.
    try:
        config = qc_collector.config.load_config(args.config)
    except Exception:
        logging.critical({"event_type": "load_config_failed", "config_file": os.path.abspath(args.config)}, exc_info=True)
        return 1
    logging.info({"event_type": "config_loaded", "config_file": os.path.abspath(args.config)})

    stop = install_signal_handlers()

    try:
        while True:
            scan_failed = False
            try:
                config = run_scan(args.config, config, stop)
            except Exception:
                # Eg. the analysis or output dir is temporarily unavailable.
                # Log it and try again on the next scan.
                logging.exception({"event_type": "scan_failed"})
                scan_failed = True

            if args.once:
                return 1 if scan_failed else 0

            # Returns early (True) if a shutdown is requested while we're waiting.
            if stop.wait(get_scan_interval_seconds(config)):
                break
            config = reload_config(args.config, config)
    except KeyboardInterrupt:
        # A second Ctrl-C after a shutdown was already requested.
        logging.warning({"event_type": "shutdown_forced"}, exc_info=True)
        return 130

    logging.info({"event_type": "shutdown_complete"})

    return 0


if __name__ == '__main__':
    sys.exit(main())
