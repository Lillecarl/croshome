{
  lib,
  buildPythonApplication,
  hatchling,
  anyio,
  httpx,
  pytestCheckHook,
}:

buildPythonApplication {
  pname = "deskmetrics";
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

  build-system = [ hatchling ];
  dependencies = [
    anyio
    httpx
  ];

  nativeCheckInputs = [ pytestCheckHook ];

  pythonImportsCheck = [
    "deskmetrics.cli"
    "deskmetrics.hostload"
  ];

  meta = {
    description = "The counters and sensors domicile-svelte's system monitor reads, pushed to VictoriaMetrics";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "deskmetrics";
  };
}
