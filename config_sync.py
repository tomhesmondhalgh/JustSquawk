r"""Bring an existing config.json up to date with newly shipped settings.

config.json is gitignored so that nobody's vocabulary, hotkeys or device choices
travel with the repository, and so an update can never overwrite them. The cost
is that settings added later never reach a machine that already has a config:
pulling brings new code, but the file it reads is whatever was written the day
it was set up.

Anything with a fallback in the code still works - that is why the parrot
appeared on a second machine while the newer hotkeys did not. Settings that only
exist in config.json, hotkey profiles above all, simply go missing.

Nothing here overwrites a value you have set. Missing keys are added; existing
ones are left exactly as they are.
"""

import json
from pathlib import Path

ROOT = Path(__file__).parent
CONFIG = ROOT / "config.json"
EXAMPLE = ROOT / "config.example.json"


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def missing_keys(config_path=CONFIG, example_path=EXAMPLE):
    """Settings present in the shipped example but absent from yours.

    Ignores the _comment entries, which are documentation rather than settings.
    """
    config, example = _load(config_path), _load(example_path)
    if config is None or example is None:
        return []
    return [key for key in example
            if not key.startswith("_comment") and key not in config]


def profile_summary(data):
    """Hotkey and mode of each profile, for comparing two configs."""
    if not data or not isinstance(data.get("profiles"), list):
        return []
    return [f"{p.get('hotkey', '?')}"
            f"{' (tap)' if p.get('mode') == 'toggle' else ''}"
            for p in data["profiles"]]


def profiles_differ(config_path=CONFIG, example_path=EXAMPLE):
    """(yours, shipped) when the hotkey sets differ, otherwise None.

    Reported rather than corrected: your hotkeys may be deliberately different,
    and silently rewriting them would be worse than leaving them stale.
    """
    config, example = _load(config_path), _load(example_path)
    if config is None or example is None:
        return None
    mine, theirs = profile_summary(config), profile_summary(example)
    return (mine, theirs) if mine != theirs else None


def sync(config_path=CONFIG, example_path=EXAMPLE, include_profiles=False):
    """Add missing settings. Returns (added_keys, error)."""
    config, example = _load(config_path), _load(example_path)
    if example is None:
        return [], f"Could not read {Path(example_path).name}"
    if config is None:
        return [], f"Could not read {Path(config_path).name}"

    added = []
    for key, value in example.items():
        if key in config:
            continue
        # Carry the explanatory comment across with the setting it describes.
        if key.startswith("_comment"):
            described = key.replace("_comment_", "")
            if described in config or any(k == described for k in example):
                config[key] = value
            continue
        config[key] = value
        added.append(key)

    if include_profiles and "profiles" in example:
        config["profiles"] = example["profiles"]
        if "profiles" not in added:
            added.append("profiles (replaced)")

    if not added:
        return [], None
    try:
        Path(config_path).write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
    except OSError as exc:
        return [], str(exc)
    return added, None


def startup_notice(config_path=CONFIG, example_path=EXAMPLE):
    """Lines to print at startup when the config has fallen behind."""
    lines = []
    missing = missing_keys(config_path, example_path)
    if missing:
        lines.append(f"config.json is missing {len(missing)} newer setting(s): "
                     f"{', '.join(missing[:6])}")
    differences = profiles_differ(config_path, example_path)
    if differences:
        mine, theirs = differences
        lines.append(f"hotkeys differ from the shipped defaults - "
                     f"yours: {', '.join(mine) or 'none'}")
        lines.append(f"                                    shipped: "
                     f"{', '.join(theirs) or 'none'}")
    if lines:
        lines.append("use the tray menu, or run: python flow.py --sync-config")
    return lines


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", action="store_true",
                        help="also replace hotkey profiles with the shipped ones")
    args = parser.parse_args()

    for line in startup_notice() or ["config.json is up to date"]:
        print(line)
    added, error = sync(include_profiles=args.profiles)
    if error:
        print(f"failed: {error}")
    elif added:
        print(f"added: {', '.join(added)}")
    else:
        print("nothing to add")
