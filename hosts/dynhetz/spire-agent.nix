# dynhetz as a "Dynamist machine": a SPIRE agent of sg1's trust domain
# (solid-kubernetes RFC-012, F3). Processes here get SPIFFE identities
# from the Workload API at /run/spire/agent/public/api.sock; sg1's
# ClusterStaticEntry objects say which (solid-kubernetes
# environments/sg1/kubernetes/spire.nix).
#
# Join: a one-time token from `spire-server token generate`, in
# ~lillecarl/.local/state/spire/join-token. systemd reads it as root, so
# it never enters the Nix store. The agent keeps its SVID and key in its
# state directory and does not use the token again; a new token is
# needed only if that directory is lost.
{ ... }:
let
  trustDomain = "sg1.dynamist.cloud";
in
{
  services.spire.agent = {
    enable = true;
    settings = {
      agent = {
        trust_domain = trustDomain;
        server_address = "spire.${trustDomain}";
        server_port = 443;
        join_token_file = "\${CREDENTIALS_DIRECTORY}/join-token";
        # Bootstrap on the web PKI: the bundle endpoint has a Let's
        # Encrypt certificate, so the first connection trusts no one blindly.
        trust_bundle_url = "https://spire-bundle.${trustDomain}";
        trust_bundle_format = "spiffe";
      };
      plugins = {
        # On disk, so a restart keeps the agent's identity: a join token
        # attests only once.
        KeyManager.disk.plugin_data.directory = "\${STATE_DIRECTORY}";
        NodeAttestor.join_token.plugin_data = { };
        WorkloadAttestor.unix.plugin_data = { };
        WorkloadAttestor.systemd.plugin_data = { };
      };
    };
  };

  systemd.services.spire-agent = {
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    serviceConfig.LoadCredential = [ "join-token:/home/lillecarl/.local/state/spire/join-token" ];
  };
}
