# This machine is too slow to build. Every build goes to dynhetz, through the
# pynixd store `dynhetz` (./pynixd.nix).
{
  # pynixd reads the client's max-jobs: 0 means no local build at all
  # (`no_local_jobs = remote-only`). With dynhetz unreachable nothing builds,
  # `builtin:` fetches included.
  nix.settings.max-jobs = 0;
}
