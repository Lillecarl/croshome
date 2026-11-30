{
  lib,
  buildPythonApplication,
  hatchling,
  anyio,
  nvidia-ml-py,
  pytestCheckHook,
}:

buildPythonApplication {
  pname = "pyfan";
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
    nvidia-ml-py
  ];

  nativeCheckInputs = [ pytestCheckHook ];

  pythonImportsCheck = [
    "pyfan"
    "pyfan.cli"
    "pyfan.gpu"
    "pyfan.hwmon"
  ];

  meta = {
    description = "Fan control from hwmon with a slow, heat-capacity-aware ramp";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "pyfan";
  };
}
