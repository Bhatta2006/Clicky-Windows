import urllib.request, json

req = urllib.request.Request("https://openrouter.ai/api/v1/models")
res = urllib.request.urlopen(req)
data = json.loads(res.read())

for m in data["data"]:
    if "glm" in m["id"].lower():
        arch = m.get("architecture", {})
        modalities = arch.get("modality", "") if isinstance(arch, dict) else ""
        print(f"{m['id']} - Modalities: {modalities}")
