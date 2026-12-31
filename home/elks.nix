# 46elks API credentials (HTTP basic auth on api.46elks.com): the API
# username and API password from the account page. 46elks ships no SDK with
# an environment convention, so the names follow its own terms. Agents use
# them for automated calls and SMS to fp4 over a Swedish number. Nothing loads
# them: a script reads the files where it wants them, so no tool bills 46elks
# by finding them in its environment.
{
  croshome.userSecrets = {
    ELKS_API_USERNAME = { };
    ELKS_API_PASSWORD = { };
  };
}
