#pragma once

namespace OpenLoco::ScriptBridge
{
    // Called once per frame from the main loop. Starts the local socket server on first call when
    // OPENLOCO_BRIDGE_SOCKET is set, then runs queued requests on the game thread.
    void poll();
}
