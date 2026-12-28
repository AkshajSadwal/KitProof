from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def read_config():
    with (ROOT / "config.toml").open("rb") as file:
        return tomllib.load(file)
