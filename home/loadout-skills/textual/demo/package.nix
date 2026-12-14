{
  lib,
  python3Packages,
  ruff,
}:

python3Packages.buildPythonApplication {
  pname = "taskboard";
  version = "0.1.0";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./src
      ./tests
    ];
  };

  build-system = [ python3Packages.setuptools ];
  dependencies = [
    python3Packages.anyio
    python3Packages.textual
  ];

  nativeCheckInputs = [
    python3Packages.pytestCheckHook
    python3Packages.pytest-textual-snapshot
    python3Packages.mypy
    ruff
  ];
  preCheck = ''
    ruff check --no-cache .
    ruff format --no-cache --check .
    mypy --cache-dir "$TMPDIR/mypy"
  '';
  pythonImportsCheck = [ "taskboard" ];

  meta = {
    description = "Small Textual task board that shows how to build and test a TUI";
    license = lib.licenses.mit;
    mainProgram = "taskboard";
  };
}
