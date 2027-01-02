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
  version = "0-unstable-2027-01-02";

  # The FP4's sensors sit behind the ADSP's Sensor Core, which sensorfw
  # cannot read. Lillecarl/waydroid-sensors' ssc-backend lane adds a libssc
  # backend on upstream main; with a second lane this becomes octopus-good.
  src = fetchFromGitHub {
    owner = "Lillecarl";
    repo = "waydroid-sensors";
    rev = "df9e8c530f40c94095e6af40f1f590514d30937e";
    hash = "sha256-29JwCc21+5DFqN16+JXEyOjdjsbpkUsnXSD0bjohFLE=";
  };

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
