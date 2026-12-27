{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  cryptography,
  tesseract,
  pillow,
  dbus,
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
  postPatch = ''
    substituteInPlace src/plugd_emrtd/ocr.py --replace-fail '@tesseract@' ${lib.getExe tesseract}
  '';
  build-system = [ hatchling ];
  dependencies = [
    plugd
    cryptography
    pillow
  ];
  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];
  pythonImportsCheck = [ "plugd_emrtd" ];
  meta = {
    description = "plugd plugin: reads and verifies passports and ID cards (ICAO 9303) over the NFC reader";
    inherit (plugd.meta) license platforms;
  };
}
