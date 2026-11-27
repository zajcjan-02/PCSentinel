import httpx

from app.config import Preferences
from app.ollama import ollama_status


def test_ollama_only_documented_readonly_status_no_inference():
    requests=[]
    def handle(request):
        requests.append(request)
        assert request.method=='GET' and request.url.path=='/api/ps'
        return httpx.Response(200,json={'models':[dict(name='qwen3-vl:8b',size=10*2**30,size_vram=8*2**30)]})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        status=ollama_status(client,Preferences())
        assert status['qwen3_vl_loaded'];assert status['models'][0]['vram_gib']==8
        assert 'Not exposed' in status['active_inference']
        assert len(requests)==1
