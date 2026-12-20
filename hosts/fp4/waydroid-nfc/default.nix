/**
  Android's NFC HAL for Waydroid on the FP4: Marathon Deckard's AIDL HAL,
  which hands NCI packets between Android's NFC stack and the kernel's NCI
  raw device (/dev/nciN), built for Android 13's INfc V1.

  Built on x86_64-linux with the NDK, which ships no other host build.
  The output is an Android binary, not a Linux one.
*/
{
  lib,
  stdenv,
  fetchurl,
  fetchgit,
  unzip,
  autoPatchelfHook,
  androidenv,
}:

let
  deckardRev = "f79f1dc271d80483e0a5268e7820e28041bac957";
  deckardHal = fetchurl {
    url = "https://raw.githubusercontent.com/patrickjquinn/Marathon-Deckard/${deckardRev}/image/build/patches/hardware_deckard/0021-nfc-Android-s-NFC-through-the-host-kernel-s-NCI-raw-.patch";
    hash = "sha256-XCEPvUeFx19NmH/vXDP6VNEMQAZZpbxv9U905nK9aEw=";
  };

  # Android 13's own aidl: a newer one generates code for binder calls
  # Android 13's libbinder_ndk lacks.
  aidl = stdenv.mkDerivation {
    pname = "aidl";
    version = "33.0.2";
    src = fetchurl {
      url = "https://dl.google.com/android/repository/build-tools_r33.0.2-linux.zip";
      sha1 = "9def17c815f46ac09024ebb674466d39d039255c";
    };
    nativeBuildInputs = [
      unzip
      autoPatchelfHook
    ];
    buildInputs = [ stdenv.cc.cc.lib ];
    unpackPhase = "unzip -q $src 'android-13/aidl' 'android-13/lib64/libc++.so*'";
    installPhase = ''
      install -Dm755 android-13/aidl $out/bin/aidl
      install -Dm644 -t $out/lib android-13/lib64/libc++.so*
    '';
  };

  aospTag = "refs/tags/android-13.0.0_r83";
  binder = fetchgit {
    url = "https://android.googlesource.com/platform/frameworks/native";
    rev = aospTag;
    sparseCheckout = [ "libs/binder/ndk" ];
    hash = "sha256-r0oEzEEN7XYfO5q96+jvoh727Wi2fyxjV0aNSB852mA=";
  };
  interfaces = fetchgit {
    url = "https://android.googlesource.com/platform/hardware/interfaces";
    rev = aospTag;
    sparseCheckout = [ "nfc/aidl" ];
    hash = "sha256-VsAxx/G5BgktLa7O0szJubHP82n110bEPgVC0VM/e3U=";
  };

  ndk =
    (androidenv.composeAndroidPackages {
      includeNDK = true;
      toolsVersion = null;
      buildToolsVersions = [ ];
      platformVersions = [ ];
      includeEmulator = false;
      includeSystemImages = false;
    }).ndk-bundle;
in
stdenv.mkDerivation {
  pname = "waydroid-nfc-hal";
  version = "0-unstable-2026-12-07";

  dontUnpack = true;

  nativeBuildInputs = [ aidl ];

  buildPhase = ''
    runHook preBuild
    patch -p1 < ${deckardHal}
    patch -p1 < ${./aidl-v1.patch}
    patch -p1 < ${./st-nfc-mode-without-reset.patch}
    patch -p1 < ${./post-init-credits.patch}

    api=${interfaces}/nfc/aidl/aidl_api/android.hardware.nfc/1
    mkdir -p gen/include gen/src obj stub
    for f in $(find $api -name '*.aidl' | sort); do
      aidl --lang=ndk --structured --stability=vintf --version=1 \
        --hash=$(tail -1 $api/.hash) -I$api -h gen/include -o gen/src $f
    done

    toolchain=$(echo ${ndk}/libexec/android-sdk/ndk-bundle/toolchains/llvm/prebuilt/linux-x86_64)
    cc=$toolchain/bin/aarch64-linux-android33-clang
    b=${binder}/libs/binder/ndk

    # The NDK's libbinder_ndk stub lacks the platform calls a HAL makes
    # (AServiceManager_addService, AIBinder_markVintfStability). Link
    # against one with every symbol of Android 13's map; the image's
    # library resolves them at run time.
    grep -oE '^\s+A[A-Za-z0-9_]+;' $b/libbinder_ndk.map.txt | tr -d ' \t;' | sort -u \
      | sed 's/.*/void &(void) {}/' > stub/stub.c
    $cc -shared -fPIC -w -Wl,-soname,libbinder_ndk.so -o stub/libbinder_ndk.so stub/stub.c

    for f in nfc/*.cpp $(find gen/src -name '*.cpp'); do
      $cc++ -c -std=c++20 -O2 -fPIC -Wall -Werror -Wno-deprecated-declarations \
        -D__ANDROID_VENDOR__ -D__ANDROID_VNDK__ \
        -I${./include} -Infc -Igen/include \
        -I$b/include_cpp -I$b/include_ndk -I$b/include_platform \
        -o obj/$(basename $f .cpp).o $f
    done
    $cc++ -o android.hardware.nfc-service.deckard obj/*.o -Lstub -lbinder_ndk -llog \
      -static-libstdc++ -pie -Wl,-z,relro -Wl,-z,now -Wl,--gc-sections -s
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 -t $out/vendor/bin/hw android.hardware.nfc-service.deckard
    install -Dm644 -t $out/vendor/etc/init nfc/android.hardware.nfc-service.deckard.rc
    install -Dm644 -t $out/vendor/etc/vintf/manifest nfc/android.hardware.nfc-service.deckard.xml
    substituteInPlace $out/vendor/etc/vintf/manifest/android.hardware.nfc-service.deckard.xml \
      --replace-fail '<version>2</version>' '<version>1</version>'
    runHook postInstall
  '';

  dontFixup = true;

  meta = {
    description = "Android NFC HAL over the kernel's NCI raw device, for Waydroid";
    homepage = "https://github.com/patrickjquinn/Marathon-Deckard";
    license = lib.licenses.gpl3Only;
    platforms = [ "x86_64-linux" ];
  };
}
