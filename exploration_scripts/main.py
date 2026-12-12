import websockets
import asyncio 
import json
from websockets.exceptions import ConnectionClosedError


payload = {
"type":"subscribe",
"product_ids":["ETH-USD"],
"channel": "level2"
}

heartbeat = {
    "type": "subscribe",
    "channel": "heartbeats"
}

async def make_request():
    uri = "wss://advanced-trade-ws.coinbase.com"
    try:
        async with websockets.connect(uri, max_size=None) as websocket:

            # Send the request 
            await websocket.send(json.dumps(payload))   
            await websocket.send(json.dumps(heartbeat))

            with open("recordings/data.json", "w", encoding="utf-8") as file:
                async for raw_message in websocket:  
                    file.write(raw_message + "\n")
            
    except ConnectionClosedError:
        print("Connection Closed")
                
                            
asyncio.run(make_request())
