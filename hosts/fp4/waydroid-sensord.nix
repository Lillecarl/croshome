{
  lib,
  stdenv,
  fetchFromGitHub,
  cmake,
  pkg-config,
  glib,
  libglibutil,
  libgbinder,
  libssc,
}:

stdenv.mkDerivation {
  pname = "waydroid-sensord";
  version = "0-unstable-2026-10-27";

  src = fetchFromGitHub {
    owner = "waydroid";
    repo = "waydroid-sensors";
    rev = "88c3536b994417262322f11145c71d5b6191227e";
    hash = "sha256-KFBwYFkfZKwWAOH63BLo/ohto5WdHojuwOGoYAZ06NM=";
  };

  # The FP4's sensors sit behind the ADSP's Sensor Core, which sensorfw
  # cannot read. The patch adds a libssc backend.
  patches = [ ./patches/waydroid-sensors-ssc-backend.patch ];

  nativeBuildInputs = [
    cmake
    pkg-config
  ];

  buildInputs = [
    glib
    libglibutil
    libgbinder
    libssc
  ];

  cmakeFlags = [ (lib.cmakeFeature "SENSORD_BACKEND" "ssc") ];

  meta = {
    description = "Android sensors HAL for Waydroid, fed by Qualcomm Sensor Core";
    homepage = "https://github.com/waydroid/waydroid-sensors";
    license = lib.licenses.gpl3Only;
    mainProgram = "waydroid-sensord";
    platforms = lib.platforms.linux;
  };
}
