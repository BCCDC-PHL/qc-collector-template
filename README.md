# QC Collector Template

This repo is intended as a starter template that can be used to create new automated QC collector tools. It follows the 
conventions used by our [routine-sequence-qc-collector](https://github.com/BCCDC-PHL/routine-sequence-qc-collector), [covid-qc-collector](https://github.com/BCCDC-PHL/covid-qc-collector) 
and [cpo-qc-collector](https://github.com/BCCDC-PHL/cpo-qc-collector) tools, and several others.

# Usage

1. "Import" into a separate GitHub repo
Start by "Importing" this repo on GitHub into a separate repo with a uniqe name (BCCDC-PHL/<YOUR_PROJECT>-qc-collector).
Using the "Import" function as opposed to "forking" the repo allows the new repo to diverge freely from this codebase
without any ongoing connection between them.

2. "Clone" the repo onto your development system
Run:

```
git clone git@github.com:BCCDC-PHL/<YOUR_PROJECT>-qc-collector.git
cd <YOUR_PROJECT>-qc-collector
```

3. Rename the entry point script

Edit the `setup.py` file:

```python
entry_points={
    "console_scripts": [
        "qc-collector = qc_collector.__main__:main",
    ]
},
```


```python
entry_points={
    "console_scripts": [
        "<YOUR_PROJECT>-qc-collector = qc_collector.__main__:main",
    ]
},
```

**Optional**: You may want to rename the `qc_collector` module itself. If you do that, then you'll need to edit any imports or
references in the codebase to match the change, including `packages` in `setup.py`.

4. Create and activate a conda environment

Create a conda environment that can be used for development of your tool. You should only need python & pip to get started.

```
conda create -n <YOUR_PROJECT>-qc-collector "python>=3.12" pip
```

Activate the conda env:

```
conda activate <YOUR_PROJECT>-qc-collector
```

5. Install this codebase in 'editable' mode.

Run:

```
pip install -e .
```

Now any changes made to the codebase will automatically be reflected in the program when it is run.

6. Prepare a `dev-config.json` file

Copy the `config_template.json` file to create a `dev-config.json`

```
cp config_template.json dev-config.json
```

Edit the `dev-config.json` file to point to the input & output locations you'd like to use while developing your tool.

7. Run the collector

```
<YOUR_PROJECT>-qc-collector --config dev-config.json
```

By default, it keeps running and scans repeatedly, waiting `scan_interval_seconds` between scans. Add `--once` to run a single scan and then exit, which is
convenient during development. (The exit status is 1 if the scan failed. Failures for individual sequencing runs are only logged.)

You should see [JSON Lines-formatted](https://jsonlines.org/) logging output similar to:

```
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "__main__", "function_name": "main", "line_num": 166, "message": {"event_type": "config_loaded", "config_file": "/path/to/dev-config.json"}}
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "core", "function_name": "scan", "line_num": 45, "message": {"event_type": "scan_start"}}
{"timestamp": "2025-06-02T16:05:20.318", "level": "INFO", "module": "core", "function_name": "write_sequencing_runs_file", "line_num": 104, "message": {"event_type": "write_sequencing_runs_file_complete", "dst_file": "/path/to/test_output/sequencing_runs.json", "num_sequencing_runs": 0}}
```

The formatting of these log messages is important for compatibility with our [Genomics Services Monitor](https://github.com/BCCDC-PHL/genomics-services-monitor). When adding logging to your project, please ensure that:

1. Each line is a valid JSON-formatted object
2. It includes the keys: `timestamp`, `level`, `module`, `function_name`, `line_num`, `message`
3. The value for the `message` key is a valid JSON-formatted object.

This is taken care of by the `JsonLinesFormatter` in `qc_collector/jsonl_logging.py`. Pass a dict with an `event_type` key as the log message (don't call `json.dumps` yourself):

```python
logging.info({"event_type": "write_library_qc_complete", "sequencing_run_id": sequencing_run.sequencing_run_id, "dst_file": dst_file})
```

Plain-string messages (eg. from third-party libraries) are wrapped as `{"event_type": "log_message", "text": "..."}`. Use `logging.exception({...})` inside an `except` block to include the traceback under a top-level `exception` key, alongside `message`.

## Error handling

Errors are handled at three boundaries in `qc_collector/__main__.py`, so the rest of the code doesn't need to be defensive:

| Boundary | Behaviour |
|---|---|
| Startup | If the config can't be loaded, or a value is missing or invalid, log a `CRITICAL` `load_config_failed` event and exit with status 1. |
| Each scan | If a scan fails (eg. the analysis dir is unavailable), log `scan_failed` and retry on the next scan. |
| Each sequencing run | If collecting outputs for one sequencing run fails, log `collect_outputs_failed` and move on to the next one. |

Within `core.py` and `parsers.py`, let exceptions propagate rather than catching them, unless you can do something useful (eg. treat an empty field as `None`). Write output files with `files.write_json_atomic`, so an interrupted collector never leaves a partially-written file behind.

On `SIGINT` (Ctrl-C) or `SIGTERM`, the collector finishes the current sequencing run, then exits cleanly. A second signal stops it immediately.

## Log files

By default, logs are written to stderr. To write them to a file instead, use the `--log-file` flag:

```
qc-collector --config config.json --log-file logs/qc-collector.log.jsonl
```

The log file is appended to (not overwritten) when the tool is restarted, and it's rotated at midnight.
Each rotated log is named with the date it covers (eg. `qc-collector.log.jsonl.2026-10-05`).
The last 90 rotated logs are kept, and older ones are deleted. This can be changed with `--log-retention-days` (use `0` to keep all of them).

## Running as a service

[`systemd/qc-collector.service`](systemd/qc-collector.service) runs the collector as a systemd user service. Check the paths in it, then install and start it:

```
mkdir -p ~/.config/systemd/user
cp systemd/qc-collector.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable qc-collector
systemctl --user restart qc-collector
```

For the service to run while the user isn't logged in, lingering must be enabled for the user (`loginctl enable-linger`).

If the service exits with an error, it's restarted after a minute. If it's started 5 times within an hour, systemd gives up, and it stays in the `failed` state.
Once you've fixed the problem, start it again:

```
systemctl --user reset-failed qc-collector
systemctl --user start qc-collector
```

Starting or restarting the service yourself counts towards the limit too. If systemd refuses to start it, use `reset-failed`.

If the service fails before it can write to its log file (eg. because of a wrong path), `systemctl --user status qc-collector` shows the exit status.
Run the `ExecStart` command by hand to see the error.

Rename the service file, and the names and paths in it, to match your project.

8. Edit the codebase to suit the needs of your project.

The main entities are defined in `model.py`:

| Entity | Meaning |
|---|---|
| `Config` | The config. Fields without a default are required, and keys with no field are ignored |
| `SequencingRun` | A sequencing run that's ready to collect, with an ID, an analysis directory and an instrument type |

A sequencing run isn't the same thing as an analysis, which is one pipeline applied to one sequencing run. A sequencing run's
`analysis_directory` may hold the outputs of several analyses. To avoid confusion, use "sequencing run" and "analysis" in your code, rather than "run" on its own.

The places you're most likely to need to change are:

| What | Where |
|---|---|
| Which sequencing runs are recognized | `InstrumentType` in `model.py`, and `SEQUENCING_RUN_ID_REGEX_BY_INSTRUMENT_TYPE` in `instrument.py` |
| When a sequencing run is ready to collect | `scan` in `core.py` |
| Which metrics are collected | `collect_library_qc`, and the `add_*_metrics` functions that it calls, in `core.py` |
| Which sequencing runs are in the index, and what it says about them | `write_sequencing_runs_file` in `core.py` |
| Additional output files | `create_output_dirs` and `collect_outputs` in `core.py` |
| Additional file formats | `parsers.py` |
| Additional config | `Config` in `model.py` |

An output file is only written once for each sequencing run, so delete it to have it re-generated. If a sequencing run has no metrics to collect, log a warning
and don't write the file, so that it's tried again on the next scan.

The index (`sequencing_runs.json`) is built from the library QC files in `output_dir`, not from what's found when scanning. So a sequencing run stays on the site once it's
been collected, even if it's then added to `excluded_runs_list`, its analysis directory is moved or deleted, or `analysis_by_run_dir` is changed. To take a sequencing run
off the site, add it to `excluded_runs_list`, then delete its files from `output_dir`. Keep it this way when you adapt the index: if it's built from
the scan, then limiting which sequencing runs are scanned hides data that's already been collected.

9. Run the tests

```
python -m unittest
```
