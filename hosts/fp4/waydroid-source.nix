/**
  Lillecarl/waydroid at octopus-good: upstream main with each change of ours as a lane joined
  by one octopus merge; each lane goes upstream as its own PR.
*/
{ fetchFromGitHub }:
{
  version = "1.6.3-unstable-2027-01-02";
  src = fetchFromGitHub {
    owner = "Lillecarl";
    repo = "waydroid";
    rev = "a200d1c80b5bd9ceae267c527d3b14d145e2d39a";
    hash = "sha256-2IFJrKXkaqoxFG4BOcdazlECmbtWgSAlr29rqeKmZlQ=";
  };
}
