function claude
    set --export BASH_ENV /etc/profile
    set --query CLAUDE_DISPLAY_ACCOUNT; or set --export CLAUDE_DISPLAY_ACCOUNT lillecarl
    # A caller's own model wins: liteclaude sets one for its gateway.
    set --query ANTHROPIC_MODEL; or set --export ANTHROPIC_MODEL "opus[1m]"
    # Model requests through teamclaude, when it runs here (dynhetz). Base-URL
    # mode, not MITM: MITM exports HTTPS_PROXY to the whole tree, and every git,
    # nix and gh an agent runs would hit a proxy that serves only Anthropic.
    # Left alone: another base URL (liteclaude's gateway), CLAUDE_CODE_OAUTH_TOKEN
    # (dclaude, sclaude: the pool would replace that login), and TEAMCLAUDE=0.
    set --local proxy http://127.0.0.1:3456
    if set --query ANTHROPIC_BASE_URL; and test "$ANTHROPIC_BASE_URL" != $proxy
        # Another gateway's; keep it.
    else if test "$TEAMCLAUDE" != 0; and not set --query CLAUDE_CODE_OAUTH_TOKEN; and command -q teamclaude
        and curl --silent --fail --max-time 1 --output /dev/null $proxy/teamclaude/status
        set --export ANTHROPIC_BASE_URL $proxy
    else
        # Inherited from a proxied session that started this shell.
        set --erase ANTHROPIC_BASE_URL
    end
    # `command -q`, not `command -v`: -v prints the resolved path, which lands
    # on this function's stdout.
    if command -q wrapty
        wrapty claude $argv
    else
        command claude $argv
    end
end
