# The Hetzner Cloud API token, named HCLOUD_TOKEN as hcloud, the hcloud Go
# SDK and Hetzner's Kubernetes controllers name it. Nothing loads it: a shell
# or a project reads the file where it wants the token.
{
  croshome.userSecrets.HCLOUD_TOKEN = { };
}
