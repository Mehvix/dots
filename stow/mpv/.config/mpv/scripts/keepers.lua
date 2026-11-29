local utils = require 'mp.utils'
local msg = require 'mp.msg'
local windows = mp.get_property('platform') == 'windows'
local pending

local function report(text, error_detail)
    if error_detail then
        msg.error(text .. ': ' .. error_detail)
    else
        msg.info(text)
    end
    mp.osd_message(text)
end

local function run(args)
    local result, err = mp.command_native({
        name = 'subprocess', args = args, playback_only = false, capture_stderr = true,
    })
    if not result then return nil, err end
    if result.status == 0 then return true end
    local detail = (result.stderr or ''):gsub('%s+$', '')
    return nil, detail ~= '' and detail or result.error_string or ('exit ' .. result.status)
end

local function move(file)
    if windows then
        -- Encode the paths so spaces, Unicode and PowerShell metacharacters stay literal.
        local function hex(path)
            return (path:gsub('.', function(c) return ('%02x'):format(c:byte()) end))
        end
        local command = [=[
$ErrorActionPreference = 'Stop'
function Decode($hex) {
    $bytes = for ($i = 0; $i -lt $hex.Length; $i += 2) {
        [Convert]::ToByte($hex.Substring($i, 2), 16)
    }
    [Text.Encoding]::UTF8.GetString([byte[]]$bytes)
}
]=] .. ("$src = Decode '%s'; $dst = Decode '%s'; "):format(hex(file.source), hex(file.destination)) .. [[
[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dst))
[IO.File]::Move($src, $dst)
]]
        return run({'powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command})
    end

    local ok, err = run({'mkdir', '-p', '--', file.dir})
    if not ok then return nil, err end
    ok, err = run({'mv', '-nT', '--', file.source, file.destination})
    if not ok then return nil, err end
    -- GNU mv -n can return success even if it did not move the file.
    if utils.file_info(file.source) then return nil, 'destination already exists' end
    return true
end

mp.register_script_message('keep-current-file', function()
    if pending then return end
    local path = mp.get_property('path')
    local index = mp.get_property_number('playlist-playing-pos', -1)
    local entry = (mp.get_property_native('playlist') or {})[index + 1]
    if not path or path:find('://', 1, true) or not entry then
        return report('No local file to move')
    end

    path = utils.join_path(mp.get_property('working-directory'), path)
    local parent, name = utils.split_path(path)
    local folder = parent:gsub('[/\\]+$', ''):match('[^/\\]+$')
    if (windows and folder and folder:lower() or folder) == 'keepers' then
        return report('Already in keepers')
    end
    local info = utils.file_info(path)
    if not info or not info.is_file then return report('No local file to move') end
    local dir = utils.join_path(parent, 'keepers')
    local destination = utils.join_path(dir, name)
    if utils.file_info(destination) then return report('Already exists in keepers: ' .. name) end

    pending = {id = entry.id, source = path, destination = destination, dir = dir,
               name = name, idle = mp.get_property('idle')}
    -- Unload first so Windows releases the file, and keep mpv alive for end-file.
    mp.set_property('idle', 'yes')
    local ok, err = mp.commandv('playlist-play-index', 'none')
    if not ok then
        mp.set_property('idle', pending.idle)
        pending = nil
        report('Could not unload file', err)
    end
end)

mp.register_event('end-file', function(event)
    if not pending or event.playlist_entry_id ~= pending.id then return end
    local file = pending
    pending = nil
    if event.reason == 'quit' then return end

    local moved, err = move(file)
    local playlist = mp.get_property_native('playlist') or {}
    for i, entry in ipairs(playlist) do
        if entry.id == file.id then
            if moved then mp.commandv('playlist-remove', i - 1) end
            if (not moved or i < #playlist) and mp.get_property_number('playlist-playing-pos', -1) < 0 then
                mp.commandv('playlist-play-index', i - 1)
            end
            break
        end
    end
    if moved then
        report('Moved to keepers: ' .. file.name)
    else
        report('Could not move to keepers', err)
    end
    mp.set_property('idle', file.idle)
end)
