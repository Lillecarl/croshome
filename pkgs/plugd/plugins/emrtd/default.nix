{
  lib,
  buildPythonPackage,
  hatchling,
  asn1crypto,
  plugd,
  callPackage,
  buildPackages,
  cryptography,
  pillow,
  rapidocr,
  dbus,
  pytestCheckHook,
}:
let
  ncnn = callPackage ./pyncnn.nix { ncnn = callPackage ./ncnn.nix { }; };
  pnnx = buildPackages.callPackage ./pnnx.nix { ncnn = buildPackages.callPackage ./ncnn.nix { }; };
  models = callPackage ./ppocr-models.nix { inherit pnnx; };
  cscas = callPackage ./cscas.nix { };
  rapidocr-ncnn = rapidocr.overridePythonAttrs (old: {
    patches = (old.patches or [ ]) ++ [ ./rapidocr-ncnn-engine.patch ];
    dependencies = old.dependencies ++ [ ncnn ];
  });
in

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
    substituteInPlace src/plugd_emrtd/ocr.py --replace-fail '@models@' ${models}
    substituteInPlace src/plugd_emrtd/__init__.py --replace-fail '@cscas@' ${cscas}
  '';
  build-system = [ hatchling ];
  dependencies = [
    plugd
    asn1crypto
    cryptography
    pillow
    rapidocr-ncnn
  ];
  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];
  pythonImportsCheck = [ "plugd_emrtd" ];
  passthru = { inherit cscas models rapidocr-ncnn; };
  meta = {
    description = "plugd plugin: reads and verifies passports and ID cards (ICAO 9303) over the NFC reader";
    inherit (plugd.meta) license platforms;
  };
}
