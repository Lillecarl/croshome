/**
  The Windows VM's agent and its host-side CLI, `vmagent`.

  `passthru.bundle` is what runs in Windows: CPython's embeddable
  distribution, with vmagent and its pure-Python dependencies beside it.
  Nothing in it is built for Windows here; the dependencies are the same
  files as the Linux ones. `vmagent install` pushes it through
  qemu-guest-agent.
*/
{
  lib,
  buildPythonPackage,
  hatchling,
  anyio,
  pillow,
  pydantic,
  qemuvm,
  idna,
  typing-extensions,
  python,
  pytestCheckHook,
  fetchurl,
  stdenvNoCC,
  unzip,
  zip,
}:
let
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./src
      ./tests
    ];
  };
  site = p: "${p}/${python.sitePackages}";

  bundle = stdenvNoCC.mkDerivation {
    pname = "vmagent-windows";
    inherit version;
    # Must match the interpreter whose pure-Python packages it carries.
    src = fetchurl {
      url = "https://www.python.org/ftp/python/${python.version}/python-${python.version}-embed-amd64.zip";
      hash = "sha256-kJBeZKhAVX2MG8T1t02z1+6F4/+yF2EcrBx4E6zqQVk=";
    };
    nativeBuildInputs = [
      unzip
      zip
    ];
    unpackPhase = ''
      mkdir python
      unzip -q $src -d python
    '';
    buildPhase = ''
      mkdir lib
      cp -r ${src}/src/vmagent ${site anyio}/anyio ${site idna}/idna lib/
      cp ${site typing-extensions}/typing_extensions.py lib/
      chmod -R u+w lib
      find lib -name __pycache__ -prune -exec rm -rf {} +
      pth=$(echo python/python*._pth)
      printf 'python${lib.versions.major python.version}${lib.versions.minor python.version}.zip\r\n.\r\n..\\lib\r\n' > "$pth"
      # zip stores no time before 1980; the store's is 1970.
      find python lib -exec touch -h -d 1980-01-02T00:00:00 {} +
    '';
    installPhase = ''
      mkdir -p $out
      zip -qrX $out/vmagent.zip python lib
    '';
  };
in
buildPythonPackage {
  pname = "vmagent";
  inherit version src;
  pyproject = true;

  build-system = [ hatchling ];
  # qemuvm on the host only: unlock types on the VM's keyboard over QMP.
  dependencies = [
    anyio
    pillow
    pydantic
    qemuvm
  ];

  makeWrapperArgs = [
    "--set-default"
    "VMAGENT_BUNDLE"
    "${bundle}/vmagent.zip"
  ];

  nativeCheckInputs = [ pytestCheckHook ];
  pythonImportsCheck = [
    "vmagent.host.cli"
    "vmagent.guest.server"
  ];

  passthru = { inherit bundle; };

  meta = {
    description = "Agent in a Windows VM and its host-side client, over a virtio-serial port";
    license = lib.licenses.mit;
    mainProgram = "vmagent";
    platforms = lib.platforms.linux;
  };
}
