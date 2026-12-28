{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  dbus,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-haptics";
  inherit (plugd) version;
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
  dependencies = [ plugd ];
  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];
  pythonImportsCheck = [ "plugd_haptics" ];
  meta = {
    description = "plugd plugin: one strength for every vibration of the phone's motor";
    inherit (plugd.meta) license platforms;
  };
}
