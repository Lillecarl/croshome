/**
  Android's external camera HAL for Waydroid, with facing and orientation per camera.

  The stock HAL reports every camera as external, and some apps open only a
  back camera. Only the 32-bit library: the camera provider is a 32-bit process.
*/
{ aosp, applyPatches }:

aosp.buildModules {
  pname = "waydroid-camera-hal";
  version = "0-unstable-2026-12-29";

  modules = [ "camera.device@3.4-external-impl" ];
  installed = [ "lib/camera.device@3.4-external-impl.so" ];

  projects = [
    "external/libexif"
    "external/libjpeg-turbo"
    "external/libyuv"
    "system/media"
  ];
  replace."hardware/interfaces" = applyPatches {
    name = "aosp13-hardware-interfaces-camera-facing";
    src = aosp.sources."hardware/interfaces";
    patches = [ ./facing-per-camera.patch ];
  };

  postInstall = ''
    install -Dm644 ${./external_camera_config.xml} $out/etc/external_camera_config.xml
  '';

  meta = {
    description = "Android external camera HAL with facing and orientation per camera";
    platforms = [ "x86_64-linux" ];
  };
}
