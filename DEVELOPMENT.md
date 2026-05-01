# aeckit-cli Development

## Local Setup

To develop the CLI locally, install it in "editable" mode:

```bash
cd /Users/nguyen/aec-projects/aeckit-org/aeckit-cli
pip install -e .
```

An editable install creates a symlink to your source code, meaning any changes you make in your IDE will take effect immediately without requiring a reinstall (see the [pip documentation on editable installs](https://pip.pypa.io/en/stable/topics/local-project-installs/#editable-installs)).

## Testing

To test the CLI, navigate to an AEC data repository (e.g., `aeckit-nmne`) to run commands against real project data:

```bash
cd /path/to/aec-data
aeckit config set --company your-company --project your-project
aeckit flow default_workflow --dry-run
```
