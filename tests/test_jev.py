"""Sends a real request to a stand-in for OpenRouter and checks both sides of it. Does not contact Jev."""
import io, json, os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); import bot
os.environ["OPENROUTER_API_KEY"] = "test"; sent = []; reply = {"answers": {"plan": {"type": "choice", "choice": "safe", "confidence": 0.8}}}
def fake(q, timeout): sent.append((q.full_url, q.headers, json.loads(q.data))); return io.BytesIO(json.dumps(reply).encode())
bot.urllib.request.urlopen = fake
s = bot.Strategist(bot.Fighter("c0001", bot.Learned())); assert s.ask({"player_hp": 0.3}) == "safe"
url, head, body = sent[0]; assert url == "https://openrouter.ai/api/v1/decisions" and head["Authorization"] == "Bearer test"
assert body["state"] == {"player_hp": 0.3} and set(body["questions"]["plan"]["criteria"]) == set(bot.PLANS)
reply["answers"]["plan"]["choice"] = "dance"
try: s.ask({}); raise SystemExit("accepted a plan that does not exist")
except ValueError: print("ok")
