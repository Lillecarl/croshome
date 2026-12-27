/**
  ncnn with its Python binding, importable as `ncnn`.

  ncnn opens libvulkan.so.1 with dlopen, so linking does not find the
  loader. glibc's dlopen searches the RUNPATH of the library that calls
  it, so the loader goes there; without it Vulkan fails with "load vulkan
  driver failed" and ncnn quietly runs on the CPU.
*/
{
  lib,
  ncnn,
  python,
  pybind11,
  vulkan-loader,
  toPythonModule,
}:

toPythonModule (
  ncnn.overrideAttrs (old: {
    pname = "python-ncnn";
    # The release tarball leaves the pybind11 submodule empty.
    postPatch = (old.postPatch or "") + ''
      substituteInPlace python/CMakeLists.txt \
        --replace-fail 'add_subdirectory(pybind11)' 'find_package(pybind11 CONFIG REQUIRED)'
    '';
    cmakeFlags = (lib.remove "-DNCNN_PYTHON=0" old.cmakeFlags) ++ [ "-DNCNN_PYTHON=1" ];
    nativeBuildInputs = old.nativeBuildInputs ++ [
      pybind11
      python
    ];
    postInstall = (old.postInstall or "") + ''
      site=$out/${python.sitePackages}/ncnn
      install -Dm644 ../python/ncnn/__init__.py $site/__init__.py
      install -Dm755 -t $site python/ncnn/ncnn*.so
      module=$(echo $site/ncnn*.so)
      rpath=$(patchelf --print-rpath $module | tr ':' '\n' | grep -v '^/build' | paste -sd:)
      patchelf --set-rpath "$out/lib''${rpath:+:$rpath}" $module
    '';
    postFixup = (old.postFixup or "") + ''
      patchelf --add-rpath ${lib.getLib vulkan-loader}/lib "$(readlink -f $out/lib/libncnn.so)"
    '';
  })
)
