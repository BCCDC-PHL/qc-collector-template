#!/usr/bin/env python

import argparse
import datetime
import logging
import os
import signal
import sys
import threading

import qc_collector.config
import qc_collector.core as core
from qc_collector.jsonl_logging import configure_logging
from qc_collector.model import Config

LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']


def install_signal_handlers() -> threading.Event:
    """
    Request a graceful shutdown on SIGINT (Ctrl-C) or SIGTERM.

    The first signal sets the returned event. The collector checks it between
    sequencing runs, and while sleeping between scans, so it never stops partway through
    collecting outputs for one. Once a shutdown has been requested, the default
    handlers are restored, so a second signal stops the process immediately.

    :return: Event that is set when a shutdown has been requested.
    :rtype: threading.Event
    """
    stop = threading.Event()

    # Python runs signal handlers in the main thread, in between whatever else it's doing. It may be
    # writing a log entry or holding the lock in `stop`, so logging or setting `stop` in a handler could fail or
    # deadlock. If it's just about to wait, the handler may not run until it's finished waiting.
    # So we have the signal number written to a pipe as soon as it arrives, and act on it in another thread.
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    signal.set_wakeup_fd(write_fd)

    def wait_for_signal():
        signum = os.read(read_fd, 1)[0]
        try:
            logging.info({"event_type": "shutdown_requested", "signal": signal.Signals(signum).name})
        finally:
            stop.set()

    threading.Thread(target=wait_for_signal, daemon=True).start()

    def restore_default_handlers(signum, frame):
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

    signal.signal(signal.SIGINT, restore_default_handlers)
    signal.signal(signal.SIGTERM, restore_default_handlers)

    return stop


def reload_config(config_path: str, previous: Config) -> Config:
    """
    Reload the config file. If it can't be loaded, log an error and keep using
    the last valid config.

    :param config_path: Path to the config file.
    :type config_path: str
    :param previous: The last config that was loaded successfully.
    :type previous: Config
    :return: The newly-loaded config, or `previous` if loading failed.
    :rtype: Config
    """
    try:
        config = qc_collector.config.load_config(config_path)
    except Exception:
        logging.exception({"event_type": "load_config_failed", "config_file": os.path.abspath(config_path)})
        return previous

    logging.info({"event_type": "config_loaded", "config_file": os.path.abspath(config_path)})

    return config


def run_scan(config_path: str, config: Config, stop: threading.Event) -> Config:
    """
    Run one complete scan: collect outputs for each sequencing run that is ready, and
    write the index of all sequencing runs that have been collected.

    The index is written before collecting too, so that sequencing runs whose data has been
    deleted are dropped from the site without waiting for the scan.

    A failure while collecting outputs for one sequencing run is logged and the scan moves
    on to the next one. Any other failure propagates to the caller and ends this
    scan.

    :param config_path: Path to the config file, reloaded before each sequencing run.
    :type config_path: str
    :param config: Application config.
    :type config: Config
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: The most recently loaded config.
    :rtype: Config
    """
    scan_start_timestamp = datetime.datetime.now()

    core.create_output_dirs(config)

    core.write_sequencing_runs_file(config)

    for sequencing_run in list(core.scan(config)):
        if stop.is_set():
            core.write_sequencing_runs_file(config)
            logging.info({"event_type": "scan_interrupted"})
            return config
        # Reload before each sequencing run so that changes to the config (eg.
        # newly-excluded sequencing runs) take effect without waiting for the next scan.
        config = reload_config(config_path, config)
        if sequencing_run.sequencing_run_id in config.excluded_sequencing_runs:
            logging.info({"event_type": "sequencing_run_excluded_during_scan", "sequencing_run_id": sequencing_run.sequencing_run_id})
            continue
        try:
            core.collect_outputs(config, sequencing_run)
        except Exception:
            logging.exception({
                "event_type": "collect_outputs_failed",
                "sequencing_run_id": sequencing_run.sequencing_run_id,
                "analysis_directory_path": sequencing_run.analysis_directory,
            })

    core.write_sequencing_runs_file(config)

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
            if stop.wait(config.scan_interval_seconds):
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
