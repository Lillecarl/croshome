{
  lib,
  buildPythonPackage,
  hatchling,
  anyio,
  pydantic,
  pytestCheckHook,
}:

# A package, not an application: the remapper's qemuvm plugin imports qemuvm.qmp.
buildPythonPackage {
  pname = "qemuvm";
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
    pydantic
  ];

  nativeCheckInputs = [ pytestCheckHook ];
  pythonImportsCheck = [
    "qemuvm.cli"
    "qemuvm.qmp"
  ];

  meta = {
    description = "One QEMU VM with VFIO passthrough under systemd, and a QMP client";
    license = lib.licenses.mit;
    mainProgram = "qemuvm";
    platforms = lib.platforms.linux;
  };
}
