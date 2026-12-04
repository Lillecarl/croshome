function claude
    set --export BASH_ENV /etc/profile
    set --query CLAUDE_DISPLAY_ACCOUNT; or set --export CLAUDE_DISPLAY_ACCOUNT lillecarl
    set --export ANTHROPIC_MODEL "opus[1m]"
    # Model requests through teamclaude, when it runs here (dynhetz). Base-URL
    # mode, not MITM: MITM exports HTTPS_PROXY to the whole tree, and every git,
    # nix and gh an agent runs would hit a proxy that serves only Anthropic.
    # Skipped under CLAUDE_CODE_OAUTH_TOKEN (dclaude, sclaude): the pool would
    # replace that login. TEAMCLAUDE=0 skips it too.
    if test "$TEAMCLAUDE" != 0; and not set --query CLAUDE_CODE_OAUTH_TOKEN; and command -q teamclaude
        and curl --silent --fail --max-time 1 --output /dev/null http://127.0.0.1:3456/teamclaude/status
        set --export ANTHROPIC_BASE_URL http://127.0.0.1:3456
    else if test "$ANTHROPIC_BASE_URL" = http://127.0.0.1:3456
        # Inherited from a proxied session that started this shell.
        set --erase ANTHROPIC_BASE_URL
    end
    # `command -q` and not `command -v`: -v writes the resolved path to stdout,
    # which inside an `if` still lands on the function's stdout, so every
    # `claude` invocation would print wrapty's store path before running. -q is
    # the same lookup with no output.
    #
    # This also drops a stray `then` -- fish has no `then` keyword, so it was
    # being passed to `command -v` as a second name to look up. That happened
    # to keep working (the builtin succeeds if any name resolves) but it meant
    # the condition was never quite testing what it read as.
    if command -q wrapty
        wrapty claude $argv
    else
        command claude $argv
    end
end
