import json

REQUIRED_KEYS = [
    'analysis_by_run_dir',
    'output_dir',
]


def get_excluded_runs(excluded_runs_path: str) -> set[str]:
    """
    Load the list of excluded runs.

    The file should have one run ID per line. Blank lines, and anything after a
    '#', are ignored. If a line has several comma-separated fields, the run ID is
    the first one.

    :param excluded_runs_path: Path to the excluded runs list.
    :type excluded_runs_path: str
    :return: IDs of excluded runs.
    :rtype: set[str]
    """
    excluded_runs = set()
    with open(excluded_runs_path, 'r') as f:
        for line in f:
            run_id = line.split('#')[0].split(',')[0].strip()
            if run_id:
                excluded_runs.add(run_id)

    return excluded_runs


def load_config(config_path: str) -> dict[str, object]:
    """
    Load the config file. If an `excluded_runs_list` is included in the config, load that too.

    :param config_path: Path to the config file.
    :type config_path: str
    :return: Application config.
    :rtype: dict[str, object]
    :raises ValueError: If the config isn't valid JSON, or a required key is missing.
    """
    with open(config_path, 'r') as f:
        config = json.load(f)

    if not isinstance(config, dict):
        raise ValueError("Config must be a JSON object")

    missing_keys = [key for key in REQUIRED_KEYS if not config.get(key)]
    if missing_keys:
        raise ValueError(f"Missing required config keys: {', '.join(missing_keys)}")

    if config.get('excluded_runs_list'):
        config['excluded_runs'] = get_excluded_runs(config['excluded_runs_list'])
    else:
        config['excluded_runs'] = set()

    return config
