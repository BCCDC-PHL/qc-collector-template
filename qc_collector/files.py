import json
import os


def write_json_atomic(path: os.PathLike, obj: object) -> None:
    """
    Write `obj` to `path` as JSON, atomically.

    The data is written to a temporary file next to `path`, which is then renamed
    over `path`. Readers (and later scans) will either see the complete old file,
    the complete new file, or no file - never a partially-written one, even if the
    process is killed mid-write.

    :param path: Destination file path.
    :type path: os.PathLike
    :param obj: JSON-serializable object to write.
    :type obj: object
    :return: None
    :rtype: None
    """
    tmp_path = f"{os.fspath(path)}.tmp"
    with open(tmp_path, 'w') as f:
        json.dump(obj, f, indent=2)
        f.write('\n')
    os.replace(tmp_path, path)
