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
references in the codebase to match the change.

4. Create and activate a conda environment

Create a conda environment that can be used for development of your tool. You should only need python & pip to get started.

```
conda create -n <YOUR_PROJECT>-qc-collector python=3 pip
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

You should see [JSON Lines-formatted](https://jsonlines.org/) logging output similar to:

```
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "__main__", "function_name": "main", "line_num": 46, "message": {"event_type": "config_loaded", "config_file": "/path/to/dev-config.json"}}
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "core", "function_name": "find_runs", "line_num": 121, "message": {"event_type": "find_runs_start"}}
{"timestamp": "2025-06-02T16:05:20.316", "level": "INFO", "module": "core", "function_name": "find_runs", "line_num": 147, "message": {"event_type": "find_runs_complete"}}
{"timestamp": "2025-06-02T16:05:20.318", "level": "INFO", "module": "__main__", "function_name": "main", "line_num": 62, "message": {"event_type": "write_runs_file_complete", "runs_file": "test_output/sequencing_runs.json"}}
```

The formatting of these log messages is important for compatibility with our [Genomics Services Monitor](https://github.com/BCCDC-PHL/genomics-services-monitor). When adding logging to your project, please ensure that:

1. Each line is a valid JSON-formatted object
2. It includes the keys: `timestamp`, `level`, `module`, `function_name`, `line_num`, `message`
3. The value for the `message` key is a valid JSON-formatted object.

This is taken care of by the `JsonLinesFormatter` in `qc_collector/jsonl_logging.py`. Pass a dict with an `event_type` key as the log message (don't call `json.dumps` yourself):

```python
logging.info({"event_type": "write_library_qc_complete", "run_id": run_id, "dst_file": dst_file})
```

Plain-string messages (eg. from third-party libraries) are wrapped as `{"event_type": "log_message", "text": "..."}`. Use `logging.exception({...})` inside an `except` block to include the traceback under the `exception` key.

## Error handling

Errors are handled at three boundaries in `qc_collector/__main__.py`, so the rest of the code doesn't need to be defensive:

| Boundary | Behaviour |
|---|---|
| Startup | If the config can't be loaded, log a `CRITICAL` `load_config_failed` event and exit with status 1. |
| Each scan | If a scan fails (eg. the analysis dir is unavailable), log `scan_failed` and retry on the next scan. |
| Each run | If collecting outputs for one run fails, log `collect_outputs_failed` and move on to the next run. |

Within `core.py` and `parsers.py`, let exceptions propagate rather than catching them, unless you can do something useful (eg. treat an empty field as `None`). Write output files with `core.write_json_atomic`, so an interrupted run never leaves a partially-written file behind.

On `SIGINT` (Ctrl-C) or `SIGTERM`, the collector finishes the current run, then exits cleanly. A second signal stops it immediately.

8. Edit the codebase to suit the needs of your project.

That's up to you!
