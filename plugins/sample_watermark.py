"""Sample plugin: adds a watermark text overlay suggestion."""
MANIFEST = {
    "name": "Sample Watermark",
    "version": "1.0.0",
    "description": "Adds configurable watermark text overlay to exports",
    "author": "AI Video Director",
    "hooks": ["on_export_start", "on_timeline_render"],
}

def on_export_start(**kwargs):
    return {"watermark": "© AI Video Director", "position": "bottom-right", "opacity": 0.3}

def on_timeline_render(**kwargs):
    return {"filter": "drawtext=text='Sample':fontsize=24:fontcolor=white@0.3:x=w-tw-10:y=h-th-10"}
