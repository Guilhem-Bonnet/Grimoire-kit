"""Le kit comme client de l'agent de chaque hôte.

``process`` tient le sous-processus. ``client`` parle ACP (Agent Client Protocol), que ``machine`` valide
(repli Python livré, oracle Rust ``grimoire_acp_core`` facultatif). ``claude_cli`` parle directement à Claude
Code, sans adaptateur. ``agents`` choisit entre les deux.
"""

from grimoire.acp.agents import AgentClient, open_client, probe_agent, runs_claude
from grimoire.acp.claude_cli import AgentOffer, ClaudeCliClient, ModelChoice
from grimoire.acp.client import AcpClient, AcpError, PermissionHandler, PermissionRequest
from grimoire.acp.machine import Machine, PyMachine, new_machine, replay, rust_backend_available
from grimoire.acp.process import AgentRefusedError

__all__ = [
    "AcpClient",
    "AcpError",
    "AgentClient",
    "AgentOffer",
    "AgentRefusedError",
    "ClaudeCliClient",
    "Machine",
    "ModelChoice",
    "PermissionHandler",
    "PermissionRequest",
    "PyMachine",
    "new_machine",
    "open_client",
    "probe_agent",
    "replay",
    "runs_claude",
    "rust_backend_available",
]
