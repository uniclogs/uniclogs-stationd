import tomllib
from pathlib import Path

import pytest

from stationd.util import Config


@pytest.mark.parametrize("config", list(Path("examples/").glob("*.toml")))
def test_example_configs_validate(config: Path) -> None:
    with config.open('rb') as f:
        Config.model_validate(tomllib.load(f))
