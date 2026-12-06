{
  lib,
  buildPythonPackage,
  hatchling,
  remapper,
  qemuvm,
  anyio,
  evdev,
  pytestCheckHook,
  systemd,
}:

buildPythonPackage {
  pname = "remapper-qemuvm";
  inherit (remapper) version;
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./70-remapper.rules
      ./pyproject.toml
      ./src
      ./tests
    ];
  };

  build-system = [ hatchling ];
  dependencies = [
    remapper
    qemuvm
    anyio
    evdev
  ];

  # services.udev.packages picks it up.
  postInstall = ''
    install -Dm444 70-remapper.rules -t $out/lib/udev/rules.d
  '';

  nativeCheckInputs = [ pytestCheckHook ];
  pythonImportsCheck = [ "remapper_qemuvm" ];

  # systemctl. systemd here is the top-level package, not the Python bindings.
  passthru.runtimeTools = [ systemd ];

  meta = {
    description = "Remapper plugin for a qemuvm VM, its USB passthrough and its input";
    inherit (remapper.meta) license platforms;
  };
}
