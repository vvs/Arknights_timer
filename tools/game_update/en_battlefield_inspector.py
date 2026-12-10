"""Offline inspection of recorded EN observations; no device or live-reader access."""
import argparse
import hashlib
import html
import json
from pathlib import Path

def read_pinned(path, digest):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("input digest mismatch")
    return raw

def current(stage, key):
    field = stage.get(key, {})
    return field.get("value") if field.get("state") == "current" else None

def normalize_record(row, maps, catalog):
    result = {"sequence": row["sequence"], "status": row["status"],
              "session": row.get("reader_session_id"), "battle": row.get("battle_id"),
              "frame": None, "unit_frame": None, "seconds": None, "resource": None,
              "map": None, "units": None, "reason": row.get("reason")}
    if row["status"] != "observed":
        return result
    stage = row["stage"]
    result.update(frame=current(stage, "fixed_frame"), seconds=current(stage, "game_time_s"),
                  resource=current(stage, "level_resource_id"))
    resource = result["resource"]
    if isinstance(resource, str):
        result["map"] = resource.lower() if resource.lower() in maps else None
    observation = row.get("unit_observation", {})
    if observation.get("status") != "candidate_observed":
        result["reason"] = observation.get("reason", "units_not_collected")
        return result
    result["unit_frame"] = observation["frame"]
    result["units"] = {}
    for kind in ("allies", "enemies"):
        domain = observation["collections"][kind]
        if domain["count"] != len(domain["entities"]):
            raise ValueError("recorded count mismatch")
        members = []
        seen = set()
        for e in domain["entities"]:
            idx = e["sample_member_index"]
            if type(idx) is not int or idx < 0 or idx in seen:
                raise ValueError("invalid sample member index")
            seen.add(idx)
            key = e.get("type_id")
            meta = catalog["characters" if kind == "allies" else "enemies"].get(key, {})
            name = meta.get("name" if kind == "allies" else "handbook_name")
            members.append({"index": idx, "type": key, "name": name or key or e["class_name"],
                            "class": e["class_name"], "position": None})
        result["units"][kind] = {"members": members, "membership": domain["membership"],
                                 "coverage": domain["identity_coverage"]}
    return result

def build_payload(rows, contexts, catalog):
    maps = {}
    for key, ctx in contexts["levels"].items():
        m = ctx["map"]
        if m["coordinates"] != "bottom-left-row-col":
            raise ValueError("map coordinate convention mismatch")
        maps[key] = {"width": m["width"], "height": m["height"],
                     "tiles": [[{"key": t["tileKey"], "buildable": t["buildableType"]}
                                for t in r] for r in m["tiles"]]}
    records = [normalize_record(row, maps, catalog) for row in rows]
    if not records:
        raise ValueError("empty recording")
    identities = [(r["session"], r["sequence"]) for r in records]
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate recording observation")
    used = {r["map"] for r in records}
    return {"records": records, "maps": {k:v for k,v in maps.items() if k in used}}

def render(payload, digest):
    data = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    return TEMPLATE.replace("__DIGEST__", html.escape(digest)).replace("__DATA__", data)

TEMPLATE = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phantom battlefield recording inspector</title>
<style>
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;background:#15191f;color:#e6edf3;margin:0;padding:24px}
main{max-width:1180px;margin:auto}h1{font-size:26px;margin:0 0 8px}h2{font-size:18px}p{line-height:1.55}.muted{color:#aab8c5}
header,.panel{background:#202730;border:1px solid #35414d;border-radius:12px;padding:18px;margin:12px 0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.map{display:grid;gap:3px;max-width:640px}
.tile{aspect-ratio:1;display:grid;place-items:center;font-size:12px;border:1px solid #58616b;border-radius:4px;background:#3b424c}
.tile[data-build=MELEE]{background:#665b45}.tile[data-build=RANGED]{background:#465f72}.tile[data-build=ALL]{background:#536b58}
.tile[data-key=tile_start]{background:#85464c}.tile[data-key=tile_end]{background:#375b88}
.tile[data-key=tile_forbidden]{background:#252b32;color:#9da6ad}
.tile{padding:3px;color:inherit;min-width:0}.tile:hover{outline:2px solid #aebdcc}.tile .markers{font-weight:bold;font-size:11px;color:#ffe1a0;overflow-wrap:anywhere}
button:disabled{opacity:.45;cursor:default}.selected{outline:2px solid #f5ce89}.toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
input[type=range]{width:100%}button{background:#394756;color:white;border:1px solid #5b6b7b;border-radius:6px;padding:8px 14px;cursor:pointer}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:7px 4px;border-bottom:1px solid #35414d}code{overflow-wrap:anywhere}img{max-width:100%;max-height:640px} .warn{color:#f5ce89}
@media(max-width:750px){.grid{grid-template-columns:1fr}body{padding:10px}}
</style>
<main><header><h1>Phantom battlefield recording inspector</h1>
<p class="muted">Offline replay only ? Static reference map ? Recorded experimental membership ? No inferred positions or cross-frame identity.</p>
<label for="seek">Recorded observation</label><input id="seek" type="range" min="0" step="1" value="0">
<div class="toolbar"><button id="prev">Previous</button> <button id="next">Next</button> <button id="last">Last accepted units</button>
<label><input id="accepted" type="checkbox"> Skip unavailable unit observations</label></div>
<p id="summary"></p></header>
<div class="grid"><section class="panel"><h2>Static reference map / manual annotations</h2><p id="resource" class="muted"></p><div id="map" class="map"></div>
<p class="muted">Rows increase upward; columns increase rightward. Red: entry; blue: exit; brown: melee; blue-grey: ranged; green: all. No live occupancy.</p>
<p id="annotation-status" class="warn"></p><div class="toolbar"><button id="clear" disabled>Clear selected annotation</button><button id="export" disabled>Export manual annotations</button></div></section>
<section class="panel"><h2>Optional screenshot comparison</h2><input id="photo" type="file" accept="image/png,image/jpeg,image/webp"><p class="muted">Select a screenshot manually. No automatic time alignment or recognition.</p>
<label><input id="aligned" type="checkbox" disabled> I checked that this screenshot corresponds to the selected observation</label><img id="preview" alt="Selected screenshot" hidden></section></div>
<div class="grid"><section class="panel"><h2>Friendly members</h2><div id="allies"></div></section><section class="panel"><h2>Enemy members</h2><div id="enemies"></div></section></div>
<p class="muted">Recording SHA-256: <code id="recording-digest">__DIGEST__</code></p></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const data=JSON.parse(document.getElementById("data").textContent), $=id=>document.getElementById(id);
const seek=$("seek");seek.max=data.records.length-1;
const annotations=new Map();let selected=null, url=null;
const record=()=>data.records[Number(seek.value)];
const key=(kind,index)=>JSON.stringify([Number(seek.value),kind,index]);
function text(parent,tag,value){let e=document.createElement(tag);e.textContent=value;parent.appendChild(e);return e}
function canAnnotate(){return !!(selected&&record().units&&data.maps[record().map]&&$("photo").files.length&&$("aligned").checked)}
function drawUnits(id,domain,reason){const root=$(id);root.replaceChildren();if(!domain){text(root,"p","Unavailable: "+(reason||"not collected"));return}
text(root,"p",domain.members.length+" recorded members | "+domain.coverage+" identity coverage");
const table=text(root,"table",""), head=text(table,"tr","");["Index","Unit / type","Position"].forEach(x=>text(head,"th",x));
for(const m of domain.members){const tr=text(table,"tr","");text(tr,"td",m.index);const cell=text(tr,"td","");const b=text(cell,"button",m.name);b.type="button";b.dataset.member=String(m.index);b.dataset.domain=id;
if(selected?.kind===id&&selected.index===m.index)b.classList.add("selected");
b.onclick=()=>{selected={kind:id,index:m.index};show()};
if(m.type&&m.type!==m.name)text(cell,"div",m.type).className="muted";const a=annotations.get(key(id,m.index));text(tr,"td",a?"Manual: "+a.row+","+a.col:"Unknown")}}
function show(){const r=record();$("summary").textContent="Observation "+r.sequence+" | "+r.status+" | Core frame "+(r.frame??"unknown")+" | Unit frame "+(r.unit_frame??"unknown")+" | "+(r.seconds===null?"Time unknown":r.seconds.toFixed(3)+" game seconds");
$("resource").textContent=r.resource||"Unknown stage";const grid=$("map");grid.replaceChildren();const m=data.maps[r.map];if(m){grid.style.gridTemplateColumns="repeat("+m.width+",minmax(0,1fr))";for(let row=m.height-1;row>=0;row--)for(let col=0;col<m.width;col++){const t=m.tiles[row][col], e=text(grid,"button",row+","+col);e.type="button";e.className="tile";e.dataset.build=t.buildable;e.dataset.key=t.key;e.dataset.row=row;e.dataset.col=col;e.title=t.key+" | "+t.buildable;
const markers=[...annotations.values()].filter(a=>a.observation_index===Number(seek.value)&&a.row===row&&a.col===col);
if(markers.length)text(e,"span",markers.map(a=>(a.domain==="allies"?"A":"E")+a.member_index).join(" ")).className="markers";
e.disabled=!canAnnotate();e.onclick=()=>{if(!canAnnotate())return;const member=r.units[selected.kind].members.find(v=>v.index===selected.index);annotations.set(key(selected.kind,selected.index),{observation_index:Number(seek.value),sequence:r.sequence,reader_session_id:r.session,battle_id:r.battle,unit_frame:r.unit_frame,level_resource_id:r.resource,domain:selected.kind,member_index:selected.index,type_id:member.type,row,col,screenshot_name:$("photo").files[0].name,source:"manual_screenshot_annotation",alignment:"user_asserted_not_verified"});show()}}}else{text(grid,"p","No matched static map")}
drawUnits("allies",r.units?.allies,r.reason);drawUnits("enemies",r.units?.enemies,r.reason);
$("annotation-status").textContent=canAnnotate()?"Select a tile for the selected member. Manual annotation only.": "Select a screenshot, confirm alignment, then select a member and tile.";
$("clear").disabled=!selected||!annotations.has(key(selected.kind,selected.index));$("export").disabled=annotations.size===0}
function navigate(index){if(index===Number(seek.value))return;seek.value=index;selected=null;$("aligned").checked=false;show()}
function step(dir){let i=Number(seek.value)+dir;while(i>=0&&i<data.records.length){if(!$("accepted").checked||data.records[i].units){navigate(i);return}i+=dir}}
seek.oninput=()=>{selected=null;$("aligned").checked=false;show()};$("prev").onclick=()=>step(-1);$("next").onclick=()=>step(1);
$("last").onclick=()=>{for(let i=data.records.length-1;i>=0;i--)if(data.records[i].units){navigate(i);return}};
$("photo").onchange=()=>{if(url)URL.revokeObjectURL(url);const f=$("photo").files[0];$("preview").hidden=!f;$("aligned").disabled=!f;$("aligned").checked=false;if(f){url=URL.createObjectURL(f);$("preview").src=url}else{$("preview").removeAttribute("src")}show()};
$("aligned").onchange=show;
$("clear").onclick=()=>{if(selected)annotations.delete(key(selected.kind,selected.index));show()};
function annotationDocument(){return {schema:"manual-battlefield-annotations-v1",recording_sha256:$("recording-digest").textContent,coordinates:"bottom-left-row-col",scope:"manual_review_only",annotations:[...annotations.values()]}}
$("export").onclick=()=>{const blob=new Blob([JSON.stringify(annotationDocument(),null,2)],{type:"application/json"}), link=document.createElement("a");const u=URL.createObjectURL(blob);link.href=u;link.download="battlefield-manual-annotations.json";link.click();setTimeout(()=>URL.revokeObjectURL(u),1000)};show();
</script></html>"""

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("recording", "maps", "catalog"):
        p.add_argument("--"+name, required=True, type=Path)
        p.add_argument("--"+name+"-sha256", required=True)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args()
    rows = [json.loads(line) for line in read_pinned(a.recording,a.recording_sha256).splitlines()]
    maps = json.loads(read_pinned(a.maps,a.maps_sha256))
    catalog = json.loads(read_pinned(a.catalog,a.catalog_sha256))
    payload = build_payload(rows,maps,catalog)
    with a.output.open("x", encoding="utf-8", newline="\n") as f:
        f.write(render(payload,a.recording_sha256))
    print("observations",len(rows),"accepted unit observations",sum(r["units"] is not None for r in payload["records"]),"maps",len(payload["maps"]))

if __name__ == "__main__":
    main()
