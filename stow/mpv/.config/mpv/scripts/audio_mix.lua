local mp = require 'mp'
local msg = require 'mp.msg'
local utils = require 'mp.utils'

local levels = {100, 100}
local selected = 1
local enabled = false  -- saved preference, even when this file cannot be mixed
local tracks          -- the two inputs when a mix is active for this file
local previous_graph, previous_aid

local config_dir = mp.command_native({'expand-path', '~~home/'})
local state_path = config_dir and config_dir ~= ''
    and utils.join_path(config_dir, 'audio-mix-state.json')

local function load_state()
    if not state_path then return end
    local file = io.open(state_path, 'r')
    if not file then return end
    local state = utils.parse_json(file:read('*a'))
    file:close()
    if type(state) ~= 'table' then return end
    enabled = state.enabled == true
    selected = state.selected == 2 and 2 or 1
    if type(state.levels) == 'table' then
        for i = 1, 2 do
            local level = state.levels[i]
            if type(level) == 'number' and level >= 0 and level <= 200 then
                levels[i] = math.floor(level)
            end
        end
    end
end

local function save_state()
    if not state_path then return end
    local file, err = io.open(state_path, 'w')
    if file then
        local written, write_err = file:write(utils.format_json({
            enabled = enabled, selected = selected, levels = levels,
        }), '\n')
        local closed, close_err = file:close()
        if written and closed then return end
        err = write_err or close_err
    end
    msg.warn('Could not save audio mix settings: ' .. tostring(err))
end

local function set_graph(graph)
    -- Let mpv restore the original option before loading the next file.
    local ok, err = mp.set_property('file-local-options/lavfi-complex', graph)
    if not ok then
        msg.warn('Could not change audio mix: ' .. tostring(err))
        mp.osd_message('Could not change audio mix')
    end
    return ok
end

local function apply_mix()
    -- 100% is half gain per input, leaving headroom for the equal mix.
    -- Disabling normalization keeps each input's gain independent.
    return set_graph(("[aid%d][aid%d]amix=inputs=2:duration=longest:normalize=0:weights='%.3f %.3f'[ao]")
        :format(tracks[1].id, tracks[2].id, levels[1] / 200, levels[2] / 200))
end

local function show_level()
    local track = tracks[selected]
    local label = track.title or track.lang
    mp.osd_message(('Audio mix: track %d%s — %d%%'):format(track.id,
        label and (' (' .. label .. ')') or '', levels[selected]))
end

local function start_mix()
    local audio = {}
    for _, track in ipairs(mp.get_property_native('track-list', {})) do
        if track.type == 'audio' then
            audio[#audio + 1] = track
            if #audio == 2 then break end
        end
    end
    if #audio < 2 then return false end

    previous_graph = mp.get_property('lavfi-complex', '')
    previous_aid = mp.get_property('aid', 'no')
    tracks = audio
    if not apply_mix() then
        tracks = nil
        return nil
    end
    -- Force a track-selection update when restoring the single-track output.
    mp.set_property('file-local-options/aid', 'no')
    return true
end

local function toggle()
    if enabled then
        if tracks then
            if not set_graph(previous_graph) then return end
            if mp.get_property('aid') ~= previous_aid then
                mp.set_property('file-local-options/aid', previous_aid)
            end
            tracks = nil
        end
        enabled = false
        mp.osd_message('Audio mix off')
    else
        local active = start_mix()
        if active == nil then return end
        enabled = true
        if active then
            show_level()
        else
            mp.osd_message('Audio mix on (waiting for two audio tracks)')
        end
    end
    save_state()
end

local function require_mix()
    if tracks then return true end
    mp.osd_message(enabled and 'Audio mix needs two audio tracks' or 'Enable audio mix with Ctrl+A first')
    return false
end

local function select_track(delta)
    if not require_mix() then return end
    selected = (selected - 1 + delta) % #tracks + 1
    save_state()
    show_level()
end

local function change_level(delta)
    if not require_mix() then return end
    local old = levels[selected]
    local new = math.max(0, math.min(200, old + delta))
    if new ~= old then
        levels[selected] = new
        if not apply_mix() then
            levels[selected] = old
            return
        end
        save_state()
    end
    show_level()
end

load_state()

mp.register_event('file-loaded', function()
    if enabled and not tracks then start_mix() end
end)

mp.register_event('end-file', function()
    tracks, previous_graph, previous_aid = nil, nil, nil
end)

mp.add_key_binding(nil, 'toggle', toggle)
mp.add_key_binding(nil, 'previous-track', function() select_track(-1) end)
mp.add_key_binding(nil, 'next-track', function() select_track(1) end)
mp.add_key_binding(nil, 'raise-level', function() change_level(5) end)
mp.add_key_binding(nil, 'lower-level', function() change_level(-5) end)
