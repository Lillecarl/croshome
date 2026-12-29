{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  dbus,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-wireguard";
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
  pythonImportsCheck = [ "plugd_wireguard" ];
  meta = {
    description = "plugd plugin: WireGuard tunnel state for the phone shell, and a switch";
    inherit (plugd.meta) license platforms;
  };
}
