"""Experimental UnitManager membership and plain entity IDs.

Only named version-pinned fields; no game writes, integrity changes or game actions.
Membership refers to the game's collection, not necessarily visible/alive units.
"""
import hashlib
import math
import re
import struct
from tools.game_update.en_observation_profile import OFFSET, PROFILE


class UnitReadError(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise UnitReadError(reason)


def unpack_q(raw):
    return struct.unpack("<Q", raw)[0]


def unpack_i(raw):
    return struct.unpack("<i", raw)[0]


def decode_obscured_fp(raw):
    """Interpret a copy of the exact EN value type; never mutate it.

    Uninitialized values, malformed flags and inconsistent active check values
    remain unavailable rather than being repaired or substituted.
    """
    layout = PROFILE["obscured_fp_layout"]
    if len(raw) != layout["size"] or raw[layout["initialized_offset"]] != 1:
        return None
    active = raw[layout["check_active_offset"]]
    if active not in (0,1):
        return None
    key = struct.unpack_from("<Q",raw,layout["key_offset"])[0]
    hidden = struct.unpack_from("<Q",raw,layout["value_offset"])[0]
    bits = key ^ hidden
    if active and bits != struct.unpack_from("<Q",raw,layout["check_value_offset"])[0]:
        return None
    signed = bits - (1<<64) if bits & (1<<63) else bits
    return signed/(1<<32)


def batches(io, requests):
    limit = getattr(io, "max_batch", 64)
    return [v for i in range(0, len(requests), limit)
            for v in io.read_many(requests[i:i+limit])]


def collect(io, controller, slot, static, core_guard_requests, core_guard_values, clock,
            tiles=False, details=False, identity_scope_key=None,
            stage_requests=(), attributes=False, cached_stats=False):
    if details:
        check(isinstance(identity_scope_key,str) and bool(identity_scope_key),"missing_identity_scope")
    check(not attributes or details,"attributes_require_details")
    check(not cached_stats or attributes,"cached_stats_require_attributes")
    # Candidate fields are deliberately isolated from previously validated core.
    o = {k: v["offset"] for k, v in PROFILE["unit_candidate_fields"].items()}
    started = clock()
    roots = list(core_guard_requests)
    expected = list(core_guard_values)
    dynamic = []
    discovery = {}
    def prefetch(requests):
        if not getattr(io, "batch_discovery", False):
            return
        pending = list(dict.fromkeys(r for r in requests if r not in discovery))
        if pending:
            values = batches(io, pending)
            check(len(values) == len(pending), "unit_response_length")
            discovery.update(zip(pending, values))

    def remember(addr, size, raw=None):
        request = (addr, size)
        if raw is None:
            if request not in discovery:
                discovery[request] = io.read(addr, size)
            value = discovery[request]
        else:
            value = raw
        roots.append((addr, size))
        expected.append(value)
        return value
    def ptr(addr):
        return unpack_q(remember(addr,8))
    class_names = {}
    def class_identity(k):
        if k not in class_names:
            class_names[k] = io.class_identity(k)
        return class_names[k]

    def identity(addr, expected_class=None):
        k = ptr(addr)
        name = class_identity(k)
        if expected_class is not None:
            check(name == expected_class, "unit_class_mismatch")
        return name

    tile_index = None
    dimensions = None
    verified_tiles = {}
    if tiles:
        map_addr = ptr(controller+o["controller_map"])
        identity(map_addr,("Map","Torappu.Battle"))
        tiles_addr = ptr(map_addr+o["map_tiles"])
        check(identity(tiles_addr)[0] == "Tiles2D","map_tiles_class_mismatch")
        array, cols, rows = struct.unpack("<Qii",remember(tiles_addr+o["tiles_header"],16))
        check(1 <= cols <= 128 and 1 <= rows <= 128 and cols*rows <= 512,
              "map_dimensions_invalid")
        check(identity(array)[0].endswith("[]"),"map_array_type_mismatch")
        check(unpack_q(remember(array+o["array_length"],8)) == cols*rows,
              "map_array_length_mismatch")
        pointers = []
        prefetch([(array+o["array_items"]+i*8,min(24,cols*rows-i)*8)
                  for i in range(0,cols*rows,24)])
        for i in range(0,cols*rows,24):
            size = min(24,cols*rows-i)*8
            pointers.extend(struct.unpack("<"+"Q"*(size//8),remember(array+o["array_items"]+i*8,size)))
        check(all(pointers) and len(set(pointers)) == len(pointers),"map_tile_membership_invalid")
        tile_index = {address:divmod(i,cols) for i,address in enumerate(pointers)}
        dimensions = {"rows":rows,"cols":cols,"coordinates":"bottom-left-row-col",
                      "evidence":"candidate_upstream_row_major"}
    manager = ptr(controller+o["controller_unit_manager"])
    identity(manager,("UnitManager","Torappu.Battle"))
    domains = {}
    seen = set()
    for kind, field, class_name in (("allies","manager_characters","Character"),
                                    ("enemies","manager_enemies","Enemy")):
        container = ptr(manager+o[field])
        identity(container,("UnorderedArray`1","Torappu"))
        array = ptr(container+o["unordered_items"])
        count = unpack_i(remember(container+o["unordered_count"],4))
        check(0 <= count <= 96, "unit_count_out_of_range")
        if array:
            array_class = identity(array)
            check(array_class[0].endswith("[]"),"unit_array_type_mismatch")
            capacity = unpack_q(remember(array+o["array_length"],8))
            check(count <= capacity <= 16384,"unit_array_capacity_invalid")
        else:
            check(count == 0,"unit_array_missing")
        members = []
        prefetch([(array+o["array_items"]+i*8,min(24,count-i)*8)
                  for i in range(0,count,24)])
        for i in range(0,count,24):
            size = min(24,count-i)*8
            raw = remember(array+o["array_items"]+i*8,size)
            members += struct.unpack("<"+"Q"*(size//8),raw)
        check(all(members) and len(set(members)) == len(members)
              and not seen.intersection(members),"unit_membership_invalid")
        seen.update(members)
        entities = []
        partial = False
        layouts = {}
        prefetch([(member,8) for member in members])
        for member in members:
            klass = ptr(member)
            name, namespace = class_identity(klass)
            accepted = (name,namespace) == (class_name,"Torappu.Battle")
            character_layout = accepted and kind == "allies"
            if kind == "allies" and (name,namespace) == ("Token","Torappu.Battle"):
                # Only use the inherited field if the verified parent chain
                # reaches Character or Entity, not merely from the class name.
                ancestor = klass
                visited = {ancestor}
                for _ in range(8):
                    ancestor = ptr(ancestor+OFFSET["class_parent"])
                    if not ancestor or ancestor in visited:
                        break
                    visited.add(ancestor)
                    if class_identity(ancestor) in (("Character","Torappu.Battle"),
                                                    ("Entity","Torappu.Battle")):
                        accepted = True
                        character_layout = class_identity(ancestor) == ("Character","Torappu.Battle")
                        break
            layouts[member] = (name, accepted, character_layout)

        # Discover known fields in phases; class checks precede any field read.
        requests = []
        for member,(name,accepted,character_layout) in layouts.items():
            if accepted:
                requests.append((member+o["entity_id"],8))
                if cached_stats:
                    requests.append((member+o["entity_attributes"],8))
                if details and (character_layout or kind == "enemies"):
                    requests.extend([(member+o["character_created" if character_layout else "enemy_created"],8),
                                     (member+o["entity_respawn_count"],4)])
            if tile_index is not None and (character_layout or (kind == "enemies" and accepted)):
                requests.append((member+o["character_root_tile" if character_layout else "enemy_current_tile"],8))
        prefetch(requests)
        strings = [ptr(member+o["entity_id"]) for member,(_,accepted,_) in layouts.items() if accepted]
        strings = list(dict.fromkeys(string for string in strings if string))
        prefetch([(string,8) for string in strings])
        for string in strings:
            identity(string,("String","System"))
        prefetch([(string+OFFSET["string_length"],4) for string in strings])
        requests = []
        for string in strings:
            length = unpack_i(remember(string+OFFSET["string_length"],4))
            if 0 < length <= 96:
                requests.append((string+OFFSET["string_data"],length*2))
        if tile_index is not None:
            for member,(_,accepted,character_layout) in layouts.items():
                if character_layout or (kind == "enemies" and accepted):
                    tile = ptr(member+o["character_root_tile" if character_layout else "enemy_current_tile"])
                    if tile in tile_index:
                        requests.append((tile,8))
        prefetch(requests)
        cached_arrays = {}
        if cached_stats:
            # Follow only the declared attribute object and its declared cache.
            attrs = {member:ptr(member+o["entity_attributes"])
                     for member,(_,accepted,_) in layouts.items() if accepted}
            prefetch([(addr,8) for addr in attrs.values() if addr])
            valid_attrs = {member:addr for member,addr in attrs.items()
                           if addr and identity(addr)==("Attributes","Torappu.Battle")}
            prefetch([(addr+o["attributes_cached"],8) for addr in valid_attrs.values()])
            arrays = {member:ptr(addr+o["attributes_cached"]) for member,addr in valid_attrs.items()}
            prefetch([(addr,8) for addr in arrays.values() if addr])
            valid_arrays = {member:addr for member,addr in arrays.items()
                            if addr and identity(addr)==("ObscuredFP[]","Torappu")}
            prefetch([(addr+o["array_length"],8) for addr in valid_arrays.values()])
            for member,addr in valid_arrays.items():
                length = unpack_q(remember(addr+o["array_length"],8))
                if 0 < length <= 64:
                    cached_arrays[member] = (valid_attrs[member],addr,length)
        for i,member in enumerate(members):
            name,accepted,character_layout = layouts[member]
            item = {"sample_member_index":i,"class_name":name}
            if accepted:
                string = ptr(member+o["entity_id"])
                if string:
                    identity(string,("String","System"))
                    length = unpack_i(remember(string+OFFSET["string_length"],4))
                    if 0 < length <= 96:
                        raw = remember(string+OFFSET["string_data"],length*2)
                        text = raw.decode("utf-16-le")
                        if re.fullmatch(r"[A-Za-z0-9_#.-]+",text):
                            item["type_id"] = text
            if details:
                item["hp_candidate"] = None
                item["instance_candidate"] = None
                if kind == "enemies":
                    item["previous_position_candidate"] = None
                if accepted:
                    dynamic.append(((member+o["entity_hp"],8), item, "hp_candidate"))
                    if character_layout or kind == "enemies":
                        created = struct.unpack("<q",remember(member+o["character_created" if character_layout else "enemy_created"],8))[0]
                        respawns = unpack_i(remember(member+o["entity_respawn_count"],4))
                        if 0 <= created <= (86400<<32) and 0 <= respawns <= 100000 and "type_id" in item:
                            # Opaque candidate identity; not an authoritative engine ID.
                            identity_parts = (identity_scope_key,kind,member,created,respawns,item["type_id"])
                            item["instance_candidate"] = hashlib.sha256(repr(identity_parts).encode("utf-8")).hexdigest()[:32]
                            item["created_time_candidate_s"] = created/(1<<32)
                            item["respawn_count_candidate"] = respawns
                    if kind == "enemies":
                        dynamic.append(((member+o["enemy_previous_position"],8), item,
                                        "previous_position_candidate"))
            if attributes:
                item.update(located_candidate=None, direction_code_candidate=None,
                            finish_reason_code_candidate=None, max_sp_candidate=None)
                if accepted:
                    for key,field,size in (
                        ("located_candidate","entity_located",1),
                        ("direction_code_candidate","entity_direction",4),
                        ("finish_reason_code_candidate","entity_finish_reason",4),
                        ("max_sp_candidate","entity_max_sp",4)):
                        dynamic.append(((member+o[field],size),item,key))
            if cached_stats:
                item["sp_candidate"] = None
                item["cached_attributes"] = {name:None for name in PROFILE["cached_attribute_indices"]}
                item["cached_attributes_status"] = "unavailable"
                item["cached_attributes_dirty_mask"] = None
                if accepted:
                    size = PROFILE["obscured_fp_layout"]["size"]
                    dynamic.append(((member+o["entity_sp"],size),item,"sp_candidate"))
                    if member in cached_arrays:
                        attr,array,length = cached_arrays[member]
                        item["cached_attributes_status"] = "candidate_cached"
                        dynamic.append(((attr+o["attributes_dirty_mask"],8),item,"cached_attributes_dirty_mask"))
                        for name,index in PROFILE["cached_attribute_indices"].items():
                            if index < length:
                                dynamic.append(((array+o["array_items"]+index*size,size),item["cached_attributes"],name))
            if tile_index is not None:
                item["tile_candidate"] = None
                if details:
                    item["tile_graphic_agreement"] = None
                if character_layout or (kind == "enemies" and accepted):
                    tile = ptr(member+o["character_root_tile" if character_layout else "enemy_current_tile"])
                    if tile in tile_index:
                        # Membership in the current map and type ancestry must both agree.
                        klass = ptr(tile)
                        visited = set()
                        for _ in range(8):
                            if not klass or klass in visited:
                                break
                            visited.add(klass)
                            if class_identity(klass) == ("Tile","Torappu.Battle"):
                                row,col = tile_index[tile]
                                item["tile_candidate"] = {"row":row,"col":col}
                                if details:
                                    if tile not in verified_tiles:
                                        graphic = ptr(tile+o["tile_graphic"])
                                        agreement = None
                                        if graphic:
                                            gklass = ptr(graphic)
                                            gname,gns = class_identity(gklass)
                                            if gns == "Torappu.Battle" and "TileGraphic" in gname:
                                                actual = struct.unpack("<ii",remember(graphic+o["graphic_grid"],8))
                                                agreement = actual == (row,col)
                                        verified_tiles[tile] = agreement
                                    item["tile_graphic_agreement"] = verified_tiles[tile]
                                break
                            klass = ptr(klass+OFFSET["class_parent"])
            if "type_id" not in item:
                partial = True
            entities.append(item)
        domains[kind] = {"membership":"complete","identity_coverage":"partial" if partial else "complete",
                         "count":count,"entities":entities}

    # Re-read all roots/headers, member pointers, class pointers and IDs.
    # Require the final confirmation pass to fit inside one logical frame.
    f = (static+OFFSET["clock_frame"],4)
    # Deduplicate identical guards, but reject inconsistent observations
    # of the same address during discovery rather than masking them.
    unique = {}
    for request,value in zip(roots,expected):
        check(request not in unique or unique[request] == value,"unit_discovery_changed")
        unique[request] = value
    roots,expected = list(unique),list(unique.values())
    # Native packed reads bracket the confirmation and the mutable values
    # with frame reads on-device, not with separate host round trips.
    # This is frame-guarded, not an atomic engine snapshot.
    requests = roots + [request for request,_,_ in dynamic] + list(stage_requests)
    if getattr(io,"max_batch",0) >= len(requests)+2:
        blocks = io.read_many([f] + requests + [f])
        start_frame, end_frame = blocks[0], blocks[-1]
        values = blocks[1:-1]
    else:
        start_frame = io.read(*f)
        values = batches(io,requests)
        end_frame = io.read(*f)
    check(start_frame == end_frame,"unit_frame_changed")
    check(values[:len(roots)] == expected,"unit_binding_changed")
    check(len(values) == len(requests),"unit_response_length")
    for (_,item,field),raw in zip(dynamic,values[len(roots):len(roots)+len(dynamic)]):
        if field == "hp_candidate":
            hp = struct.unpack("<q",raw)[0]/(1<<32)
            if 0 <= hp <= 1000000000:
                item[field] = hp
        elif field == "previous_position_candidate":
            x,y = struct.unpack("<ff",raw)
            if math.isfinite(x) and math.isfinite(y) and abs(x)<=10000 and abs(y)<=10000:
                item[field] = {"x":x,"y":y,"scope":"engine_previous_frame_unmapped"}
        elif field == "located_candidate":
            if raw in (b"\x00",b"\x01"):
                item[field] = bool(raw[0])
        elif field == "cached_attributes_dirty_mask":
            item[field] = unpack_q(raw)
        elif field == "sp_candidate" or field in PROFILE["cached_attribute_indices"]:
            value = decode_obscured_fp(raw)
            if value is not None and abs(value)<=1000000000 and (field not in ("sp_candidate","max_hp_candidate") or value>=0):
                item[field] = value
        else:
            value = unpack_i(raw)
            limit = 100000 if field == "max_sp_candidate" else 255
            if 0 <= value <= limit:
                item[field] = value
    if cached_stats:
        for domain in domains.values():
            for item in domain["entities"]:
                cache = item["cached_attributes"]
                mask = item["cached_attributes_dirty_mask"]
                if mask is not None:
                    # Do not advertise potentially dirty cache entries as fresh.
                    for name,index in PROFILE["cached_attribute_indices"].items():
                        if mask & (1<<index):
                            cache[name] = None
                    item["cached_attributes_status"] = ("candidate_cached" if all(v is not None for v in cache.values())
                                                       else "partial_cached" if any(v is not None for v in cache.values())
                                                       else "unavailable")
    ended = clock()
    check(0 <= ended-started <= 200,"unit_observation_expired")
    result = {"status":"candidate_observed","scope":"unit_manager_membership",
            "identity_scope":"sample_only","frame":struct.unpack("<I",end_frame)[0],
            "sampled_ms":started,"validated_ms":ended,"collections":domains}
    if stage_requests:
        # Private transport back to Reader; never exposed as raw bytes in JSON.
        result["_stage_confirmation"] = values[len(roots)+len(dynamic):]
    if details:
        result["identity_scope"] = "reader_epoch_object_creation_respawn_candidate"
        result["attribute_scope"] = ("plain_and_cached_fields_candidate_not_independently_validated" if cached_stats
                                     else "plain_fields_candidate_not_independently_validated")
    if dimensions is not None:
        result["map_dimensions"] = dimensions
        result["tile_scope"] = "candidate_root_or_current_tile_not_continuous_position"
    return result
