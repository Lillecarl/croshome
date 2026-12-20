/**
  pyannote speaker diarization on a GPU, as the `diarize` CLI.

  `backend = "openvino"`: Intel GPUs. torch stays the CPU build from nixpkgs;
  the two networks run through OpenVINO, and the wrapper points the OpenCL
  loader at intel-compute-runtime, so no `hardware.graphics` change is needed.

  `backend = "cuda"`: NVIDIA GPUs. torch and torchaudio swap for the CUDA
  wheels in a private Python package set, so nothing outside this package
  rebuilds.
*/
{
  lib,
  python3,
  intel-compute-runtime,
  backend,
}:
let
  python =
    if backend == "cuda" then
      python3.override {
        self = python;
        packageOverrides = _: prev: {
          torch = prev.torch-bin;
          torchaudio = prev.torchaudio-bin;
        };
      }
    else
      python3;
  ps = python.pkgs;
in
assert lib.assertOneOf "backend" backend [
  "cuda"
  "openvino"
];
ps.buildPythonApplication {
  pname = "diarize-${backend}";
  version = "0.1.0";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./src
    ];
  };

  build-system = [ ps.hatchling ];
  dependencies = [
    ps.pyannote-audio
    ps.torch
    ps.torchaudio
  ]
  ++ lib.optionals (backend == "openvino") [ ps.openvino ];

  makeWrapperArgs = lib.optionals (backend == "openvino") [
    "--set-default"
    "OCL_ICD_VENDORS"
    "${intel-compute-runtime}/etc/OpenCL/vendors"
  ];

  pythonImportsCheck = [ "diarize.cli" ] ++ lib.optionals (backend == "openvino") [ "diarize.openvino" ];

  meta = {
    description = "Speaker diarization with pyannote on an Intel or NVIDIA GPU";
    license = lib.licenses.mit;
    platforms = [ "x86_64-linux" ];
    mainProgram = "diarize";
  };
}
