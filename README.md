# pytest-dependency-picker

A pytest plugin that selects and runs only tests affected by changed Python import dependencies and Git status.

## Installation
```sh
uv add --dev git+ssh://github.com/zhoulingyu-mid/pytest-dependency-picker.git@v0.1.0
```

## Usage
```sh
pytest --dep-picker main
```

```sh
pytest --dep-picker HEAD~5
```

## Development
A make file (with a few dev scripts) is available for common routine. Run `make` at the
project root to explore.
