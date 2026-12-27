{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  cryptography,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-emrtd";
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
  dependencies = [
    plugd
    cryptography
  ];
  nativeCheckInputs = [ pytestCheckHook ];
  pythonImportsCheck = [ "plugd_emrtd" ];
  meta = {
    description = "plugd plugin: reads and verifies passports and ID cards (ICAO 9303) over the NFC reader";
    inherit (plugd.meta) license platforms;
  };
}
