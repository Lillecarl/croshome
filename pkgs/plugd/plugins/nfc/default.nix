{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  dbus,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-nfc";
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
  pythonImportsCheck = [ "plugd_nfc" ];
  meta = {
    description = "plugd plugin: the NFC reader for Domicile apps, handed over from Android";
    inherit (plugd.meta) license platforms;
  };
}
