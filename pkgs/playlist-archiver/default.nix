{
  lib,
  buildPythonApplication,
  hatchling,
  yt-dlp,
  pydantic,
  ffmpeg-headless,
  pytestCheckHook,
}:

buildPythonApplication {
  pname = "playlist-archiver";
  version = "0.1.0";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./src
      ./tests
    ];
  };

  build-system = [ hatchling ];
  dependencies = [
    yt-dlp
    pydantic
  ];

  # yt-dlp runs ffmpeg for the metadata and the cover.
  makeWrapperArgs = [
    "--prefix"
    "PATH"
    ":"
    (lib.makeBinPath [ ffmpeg-headless ])
  ];

  nativeCheckInputs = [ pytestCheckHook ];

  pythonImportsCheck = [
    "playlist_archiver.archive"
    "playlist_archiver.cli"
    "playlist_archiver.config"
    "playlist_archiver.state"
    "playlist_archiver.tags"
  ];

  meta = {
    description = "Archive playlists with yt-dlp, one after another, with state in SQLite";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "playlist-archiver";
  };
}
