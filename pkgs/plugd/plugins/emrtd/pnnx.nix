{
  lib,
  stdenv,
  cmake,
  ncnn,
  python3Packages,
  onnxruntime,
  protobuf,
}:
let
  inherit (python3Packages) torch;
in
stdenv.mkDerivation {
  pname = "pnnx";
  # pnnx from ncnn's own tree, so converted models match the ncnn runtime.
  inherit (ncnn) version src;
  sourceRoot = "source/tools/pnnx";

  # The tests need Python's development files and run nothing this build uses.
  # Torch 2.15's headers refuse anything older than C++20; pnnx asks for 17.
  # protobuf's own config must load before torch's: torch then keeps its
  # targets, which carry the abseil libraries protobuf 36 links against.
  postPatch = ''
    substituteInPlace CMakeLists.txt \
      --replace-fail 'add_subdirectory(tests)' "" \
      --replace-fail $'\nPNNXProbeForPyTorchInstall()' $'\nfind_package(protobuf CONFIG REQUIRED)\nPNNXProbeForPyTorchInstall()' \
      --replace-fail 'set(CMAKE_CXX_STANDARD 17)' 'set(CMAKE_CXX_STANDARD 20)'
    substituteInPlace src/CMakeLists.txt \
      --replace-fail 'set(CMAKE_CXX_STANDARD 17)' 'set(CMAKE_CXX_STANDARD 20)'
    # pnnx expects a static onnxruntime that carries the onnx protobuf code.
    # nixpkgs' shared one keeps those symbols hidden, so pnnx links its own.
    substituteInPlace src/CMakeLists.txt \
      --replace-fail 'add_dependencies(onnxruntime::onnxruntime onnxproto)' \
        'set_property(TARGET onnxruntime::onnxruntime APPEND PROPERTY INTERFACE_LINK_LIBRARIES onnxproto)'
    # A type name passed as the format string; -Werror=format-security rejects it.
    substituteInPlace src/ir.cpp \
      --replace-fail 'fprintf(paramfp, type_to_string(' 'fprintf(paramfp, "%s", type_to_string('
  '';

  strictDeps = true;
  nativeBuildInputs = [
    cmake
    protobuf
  ];
  # protobuf before torch: torch-dev's include dir also holds protobuf 3.21
  # headers, and the first -isystem wins.
  buildInputs = [
    protobuf
    torch
    onnxruntime
  ];

  cmakeFlags = [
    (lib.cmakeFeature "Torch_DIR" "${lib.getDev torch}/share/cmake/Torch")
    # pnnx takes headers and library from one prefix; nixpkgs splits them.
    # find_library falls back to CMAKE_PREFIX_PATH, which holds onnxruntime's lib.
    (lib.cmakeFeature "onnxruntime_INSTALL_DIR" "${lib.getDev onnxruntime}")
    (lib.cmakeBool "PNNX_TNN2PNNX" false)
  ];

  meta = {
    description = "Converter from PyTorch and ONNX models to ncnn";
    homepage = "https://github.com/Tencent/ncnn/tree/master/tools/pnnx";
    license = lib.licenses.bsd3;
    mainProgram = "pnnx";
  };
}
