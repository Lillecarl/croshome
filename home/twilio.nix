# Twilio API credentials, named as Twilio's own SDKs read them from the
# environment: an API key (TWILIO_API_KEY, TWILIO_API_SECRET) and the account
# it belongs to (TWILIO_ACCOUNT_SID). Agents use them for automated test
# calls to fp4. Nothing loads them: a shell or a script reads the files where
# it wants them, so no tool bills Twilio by finding them in its environment.
{
  croshome.userSecrets = {
    TWILIO_ACCOUNT_SID = { };
    TWILIO_API_KEY = { };
    TWILIO_API_SECRET = { };
  };
}
