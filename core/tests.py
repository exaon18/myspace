import asyncio
import json
import time
import websockets

SERVER_URL = "wss://4cs356fv-8000.inc1.devtunnels.ms/wss/campfire/"
TOTAL_PLAYERS = 8

state = {
    "start_time": None,
    "eighth_player_joined_time": None,
    "game_started_time": None,
}

async def player_client(player_id: int):
    client_label = f"Player_{player_id}"
    
    try:
        async with websockets.connect(SERVER_URL) as ws:
            print(f"✅ [{client_label}] Connected")

            async for raw_msg in ws:
                try:
                    data = json.loads(raw_msg)
                    msg_type = data.get("type")
                    
                    # Track when the camp hits 8 players
                    if msg_type == "user_joined":
                        users_count = data.get("users_in_camp")
                        print(f"👥 [{client_label}] Camp count now: {users_count}")
                        if users_count == TOTAL_PLAYERS and state["eighth_player_joined_time"] is None:
                            state["eighth_player_joined_time"] = time.time()
                            elapsed = state["eighth_player_joined_time"] - state["start_time"]
                            print(f"⏱️ [Milestone] 8th player join detected! ({elapsed:.3f}s from test start)")
                            
                    # Track role assignment / game start delay
                    elif msg_type == "game_started" and "roles" in data:
                        if state["game_started_time"] is None:
                            state["game_started_time"] = time.time()
                            if state["eighth_player_joined_time"]:
                                delay = state["game_started_time"] - state["eighth_player_joined_time"]
                                print(f"⚡ [TIMER CHECK] 'game_started' triggered **{delay:.3f}s** after 8th player joined.")
                            else:
                                print(f"⚡ [TIMER CHECK] 'game_started' received.")
                        
                        roles_map = data["roles"]
                        print(f"🎯 [{client_label}] ASSIGNED ROLES MAP: {roles_map}")
                        
                except json.JSONDecodeError:
                    print(f"📩 [{client_label}] Raw message: {raw_msg}")

    except Exception as e:
        print(f"❌ [{client_label}] Connection error: {e}")

async def main():
    print(f"🚀 Spawning {TOTAL_PLAYERS} connections with a 3s delay each...")
    state["start_time"] = time.time()
    
    tasks = []
    for i in range(1, TOTAL_PLAYERS + 1):
        task = asyncio.create_task(player_client(i))
        tasks.append(task)
        await asyncio.sleep(3)  # Wait 3 seconds before spinning up the next connection
        
    # Keep running to capture incoming messages from all connected sockets
    await asyncio.gather(*tasks)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nSimulation ended.")