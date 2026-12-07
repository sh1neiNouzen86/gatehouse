# gatehouse-agent (systemd user service)

Runs the Linux discovery agent as a user service.

## Setup — all commands run by the owner, not done by this repo

Create `~/.config/gatehouse/agent.env` — first run `mkdir -p ~/.config/gatehouse` (mode 600, never commit it):

    GATEHOUSE_AGENT_TOKEN=<token from the API's .env>
    GATEHOUSE_API_URL=http://127.0.0.1:8787
    GATEHOUSE_NODE_NAME=<node name; omit to use the hostname>

    chmod 600 ~/.config/gatehouse/agent.env

Copy the unit and enable it:

    cp deploy/systemd/gatehouse-agent.service ~/.config/systemd/user/
    systemctl --user daemon-reload
    systemctl --user enable --now gatehouse-agent

## Logs and stop — run by the owner, not done by this repo

    journalctl --user -u gatehouse-agent
    systemctl --user stop gatehouse-agent
    systemctl --user disable gatehouse-agent
