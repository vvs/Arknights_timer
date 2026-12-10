"""Pinned build profile and exact static stage reference lookup."""
import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType

PROFILE_PATH = Path(__file__).with_name("profiles") / "en-37.7.41-observation.json"
FIELD_NAMES = {
    "class_identity", "class_parent", "class_static", "object_native",
    "controller_scheduler", "controller_state", "controller_level_resource",
    "scheduler_controller", "scheduler_total", "clock_frame", "clock_fixed",
    "clock_float", "clock_delta", "string_length", "string_data",
}


def load_profile(path=PROFILE_PATH):
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    if data["schema"] != 1 or data["package"] != "com.YoStarEN.Arknights":
        raise ValueError("unsupported profile")
    if set(data["fields"]) != FIELD_NAMES:
        raise ValueError("missing or unexpected field definitions")
    for field in data["fields"].values():
        if (type(field["offset"]) is not int or not 0 <= field["offset"] <= 4096
                or field["evidence"] not in ("runtime_checked", "extracted_runtime_checked")):
            raise ValueError("unsupported field definition")
    unit_fields = data["unit_candidate_fields"]
    expected_unit_fields = {
        "controller_unit_manager", "manager_characters", "manager_enemies",
        "unordered_items", "unordered_count", "array_length", "array_items", "entity_id",
        "controller_map", "map_tiles", "tiles_header", "character_root_tile", "enemy_current_tile",
        "character_created", "enemy_created", "entity_respawn_count", "entity_hp",
        "enemy_previous_position", "tile_graphic", "graphic_grid",
        "entity_located", "entity_direction", "entity_finish_reason", "entity_max_sp",
        "entity_sp", "entity_attributes", "attributes_cached", "attributes_dirty_mask",
    }
    if set(unit_fields) != expected_unit_fields:
        raise ValueError("unexpected unit candidate definitions")
    for field in unit_fields.values():
        if (type(field["offset"]) is not int or not 0 <= field["offset"] <= 4096
                or field["evidence"] not in ("extracted_runtime_checked",
                                              "upstream_candidate", "extracted_candidate")):
            raise ValueError("invalid unit candidate definition")
    if data["obscured_fp_layout"] != {
        "size":40,"key_offset":0,"value_offset":8,"initialized_offset":16,
        "check_value_offset":24,"check_active_offset":32,
        "evidence":"extracted_value_type_layout_and_upstream_encoding",
    }:
        raise ValueError("unsupported numeric layout")
    if data["cached_attribute_indices"] != {
        "max_hp_candidate":0,"atk_candidate":1,"def_candidate":2,"res_candidate":3,
        "cost_candidate":4,"block_count_candidate":5,"move_speed_candidate":6,
        "attack_speed_candidate":7,"base_attack_time_candidate":8,
    }:
        raise ValueError("unsupported cached attribute indices")
    if data["counter_candidate_fields"] != {
        "player_side":24,"cost_manager":264,"cost_owner":16,"cost_table":32,"cost_value":16,
        "life_table":184,"limit_table":192,"deck_table":176,"unit_manager":688,"active_count_table":48,
        "finished":44,"killed":64,"valid_finished":84,"valid_killed":104,"valid_missed":124,
        "deck_side":160,"deck_cards":80,"card_deck":16,"card_remaining":24,"card_data":32,"data_id":16,
        "data_is_token":144,"card_infinite":476,
    }:
        raise ValueError("unsupported counter candidate fields")
    if data["lifecycle_candidate_fields"] != {
        "loaded":512,"result":536,"pause_state":624,"pause_keys":16,"listset_items":16,"list_count":24,
    } or data["lifecycle_enums"] != {
        "state":{"0":"initializing","1":"preparing","2":"playing","3":"finished"},
        "result":{"0":"not_yet","1":"win","2":"lose"},
    }:
        raise ValueError("unsupported lifecycle profile")
    if data["stone_candidate_fields"] != {
        "controller_map":40,"map_tiles":48,"tiles_header":16,
        "array_length":24,"array_items":32,"controller_environment":112,
        "environment_registry":16,"environment_id":72,"environment_managers":32,
        "manager_maps":136,"list_items":16,"dictionary_entries":24,
        "map_stone_type":16,"map_dictionary":24,"info_triggered":16,
    } or data["stone_layout_evidence"] != "extracted_EN_fields_upstream_generic_container_candidate":
        raise ValueError("unsupported Stone profile")
    return data, hashlib.sha256(raw).hexdigest()


PROFILE, PROFILE_DIGEST = load_profile()
OFFSET = MappingProxyType({k: v["offset"] for k, v in PROFILE["fields"].items()})


def valid_resource(value):
    return (isinstance(value, str) and 1 <= len(value) <= 96
            and re.fullmatch(r"[A-Za-z0-9_./-]+", value) is not None
            and all(part not in ("", ".", "..") for part in value.split("/")))


def load_stage_index(path):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != PROFILE["stage_table"]["sha256"]:
        raise ValueError("stage table digest mismatch")
    return make_stage_index(json.loads(raw)["stages"])


def make_stage_index(stages):
    index = {}
    for key, record in stages.items():
        resource = record.get("levelId")
        if valid_resource(resource) and record.get("stageId") == key:
            index.setdefault(resource, []).append({
                "stage_id": key, "code": record.get("code"),
                "name": record.get("name"),
            })
    # Never select an arbitrary variant when resource ID is shared.
    return {key: values[0] for key, values in index.items() if len(values) == 1}
