# aid's web UI behind a local dex (../../modules/home/aid-dex.nix). Both
# listen on localhost; ./dev-proxy.nix serves them over the WireGuard tunnel
# with TLS. A plain port forward to 127.0.0.1:37815 cannot log in: the
# redirect URI and the Secure session cookie both name the https origin.
{
  imports = [ ../../modules/home/aid-dex.nix ];

  croshome.aidDex = {
    enable = true;
    email = "lillecarl@dynhetz.local";
    # ./dev-proxy.nix's names. Ports here and in its `named` must agree.
    baseUrl = "https://aid.dynhetz.lillecarl.com";
    issuer = "https://dex.dynhetz.lillecarl.com/dex";
  };
}
