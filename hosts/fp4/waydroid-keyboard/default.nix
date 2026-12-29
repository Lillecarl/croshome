/**
  Android's input method when the host's keyboard types: it draws nothing and
  reports text fields to hwcomposer (`../waydroid-hwcomposer/text-input.patch`).

  `app/HostKeyboard/HostKeyboard.apk` goes under Android's /system. Its height
  comes from the property persist.waydroid.keyboard_height, in Android's pixels.
*/
{
  lib,
  stdenvNoCC,
  fetchurl,
  aapt,
  apksigner,
  jdk17_headless,
  zip,
  aosp,
}:
let
  # Android 13 with its hidden API, which the SDK's android.jar lacks.
  framework = fetchurl {
    url = "https://repo1.maven.org/maven2/org/robolectric/android-all/13-robolectric-9030017/android-all-13-robolectric-9030017.jar";
    sha256 = "6e67dca81d30295e31ee6a28cfb601b6b66aaeaee51a92386ed099a64cea5996";
  };
  r8 = fetchurl {
    url = "https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.7.18/r8-8.7.18.jar";
    sha256 = "58366f77067207c39a17d469de7b05701d2877212a9c55201bcb0af43e59e903";
  };
  # AOSP's public test key, which signs Waydroid's images. With it the app may
  # run as the system user.
  key = "${aosp.sources."build/make"}/target/product/security/platform";
in
stdenvNoCC.mkDerivation {
  pname = "waydroid-host-keyboard";
  version = "1";

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./AndroidManifest.xml
      ./res
      ./src
    ];
  };

  strictDeps = true;
  __structuredAttrs = true;
  nativeBuildInputs = [
    aapt
    apksigner
    jdk17_headless
    zip
  ];

  buildPhase = ''
    runHook preBuild
    aapt2 compile --dir res -o res.zip
    aapt2 link -I ${framework} --manifest AndroidManifest.xml -o app.apk res.zip
    mkdir classes dex
    javac --release 11 -Werror -Xlint:deprecation -cp ${framework} -d classes src/*.java
    java -cp ${r8} com.android.tools.r8.D8 --release --min-api 33 \
      --lib ${framework} --output dex $(find classes -name '*.class')
    touch -d @315532800 dex/classes.dex
    TZ=UTC zip -jqX app.apk dex/classes.dex
    # Android maps resources.arsc, so it must be aligned; apksigner keeps that.
    apksigner sign --key ${key}.pk8 --cert ${key}.x509.pem --out HostKeyboard.apk app.apk
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out/app/HostKeyboard HostKeyboard.apk
    runHook postInstall
  '';

  meta = {
    description = "Android input method that leaves typing to the host's keyboard";
    platforms = [ "x86_64-linux" ];
  };
}
