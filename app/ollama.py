import time


def ollama_status(client, preferences):
    if not preferences.ollama_enabled:
        return dict(status='disabled', models=[])
    try:
        response = client.get(preferences.ollama_url + '/api/ps', timeout=2)
        response.raise_for_status()
        models = [dict(name=m.get('name'), size_gib=m.get('size', 0) / 2**30,
                       vram_gib=m.get('size_vram', 0) / 2**30, expires_at=m.get('expires_at'))
                  for m in response.json()['models']]
        return dict(status='ok', models=models, qwen3_vl_loaded=any('qwen3' in str(m['name']).lower() and 'vl' in str(m['name']).lower() for m in models),
                    active_inference='Not exposed by Ollama /api/ps', at=time.time())
    except Exception:
        return dict(status='unavailable', models=[], detail='Ollama is not reachable. No inference was requested.')
