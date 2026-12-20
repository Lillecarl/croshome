{ pkgs, ... }:

let
  # The NDK runs only on x86_64-linux hosts, so the HAL builds there.
  buildPkgs = import pkgs.path {
    system = "x86_64-linux";
    config = {
      allowUnfree = true;
      android_sdk.accept_license = true;
    };
  };
  hal = buildPkgs.callPackage ./waydroid-nfc { };

  overlay = "/var/lib/waydroid/overlay/vendor";

  # NfcNci stays up only with android.hardware.nfc.any declared.
  features = pkgs.writeText "android.hardware.nfc.xml" ''
    <permissions>
        <feature name="android.hardware.nfc" />
        <feature name="android.hardware.nfc.any" />
        <feature name="android.hardware.nfc.hce" />
    </permissions>
  '';

  # AOSP's default (system/nfc conf/, lineage-20.0). Waydroid's /system/etc
  # copy is empty, and libnfc then defaults SCREEN_OFF_POWER_STATE to 0:
  # power-off sleep closes the HAL, closing /dev/nci0 powers the ST21NFCD
  # off, and the stack times out on the reset that follows. /vendor/etc
  # wins over /system/etc in libnfc's search.
  libnfcConf = ./waydroid-nfc/libnfc-nci.conf;
in
{
  # Tests /dev/nci0 without Android: reads an ID card's eMRTD SELECT answer.
  environment.systemPackages = [
    (pkgs.writers.writePython3Bin "nci-probe" {
      flakeIgnore = [ "E501" ];
    } (builtins.readFile ./nci_probe.py))
  ];

  # Android's NFC stack runs NCI itself: the kernel hands it the ST21NFCD
  # through /dev/nci0 (kernel patch in the Mobile NixOS fork), and Waydroid
  # binds the node into the container. While Android holds it, the host's
  # own NFC (nfctool, neard) gets EBUSY.
  systemd.services.waydroid-nfc = {
    description = "Give Waydroid Android's NFC HAL";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    serviceConfig.Type = "oneshot";
    # Copies, not links: the container cannot see /nix/store.
    script = ''
      install -Dm755 -t ${overlay}/bin/hw ${hal}/vendor/bin/hw/android.hardware.nfc-service.deckard
      install -Dm644 -t ${overlay}/etc/init ${hal}/vendor/etc/init/android.hardware.nfc-service.deckard.rc
      install -Dm644 -t ${overlay}/etc/vintf/manifest ${hal}/vendor/etc/vintf/manifest/android.hardware.nfc-service.deckard.xml
      install -Dm644 ${features} ${overlay}/etc/permissions/android.hardware.nfc.xml
      install -Dm644 ${libnfcConf} ${overlay}/etc/libnfc-nci.conf
    '';
  };
}
