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

local function hex(path)
    -- Keep spaces, Unicode and PowerShell metacharacters literal.
    return (path:gsub('.', function(c) return ('%02x'):format(c:byte()) end))
end

local function powershell(command)
    local prelude = [=[
$ErrorActionPreference = 'Stop'
function Decode($hex) {
    $bytes = for ($i = 0; $i -lt $hex.Length; $i += 2) {
        [Convert]::ToByte($hex.Substring($i, 2), 16)
    }
    [Text.Encoding]::UTF8.GetString([byte[]]$bytes)
}
]=]
    return run({'powershell.exe', '-NoProfile', '-NonInteractive', '-Command', prelude .. command})
end

local function trash(file)
    if windows then
        -- Keep shell dialogs enabled so Windows can warn when it cannot recycle a file.
        return powershell(("$src = Decode '%s'; "):format(hex(file.source)) .. [[
Add-Type -AssemblyName Microsoft.VisualBasic
[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($src, 'AllDialogs', 'SendToRecycleBin', 'ThrowException')
if ([IO.File]::Exists($src)) { throw 'File still exists' }
]])
    end
    return run({'gio', 'trash', '--', file.source})
end

local function move(file)
    if windows then
        return powershell(("$src = Decode '%s'; $dst = Decode '%s'; "):format(hex(file.source), hex(file.destination)) .. [[
[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dst))
[IO.File]::Move($src, $dst)
]])
    end

    local ok, err = run({'mkdir', '-p', '--', file.dir})
    if not ok then return nil, err end
    ok, err = run({'mv', '-nT', '--', file.source, file.destination})
    if not ok then return nil, err end
    -- GNU mv -n can return success even if it did not move the file.
    if utils.file_info(file.source) then return nil, 'destination already exists' end
    return true
end

local function queue_move(target)
    if pending then return end
    local path = mp.get_property('path')
    local index = mp.get_property_number('playlist-playing-pos', -1)
    local entry = (mp.get_property_native('playlist') or {})[index + 1]
    if not path or path:find('://', 1, true) or not entry then
        return report('No local file to move')
    end

    path = utils.join_path(mp.get_property('working-directory'), path)
    local parent, name = utils.split_path(path)
    local info = utils.file_info(path)
    if not info or not info.is_file then return report('No local file to move') end

    local file = {id = entry.id, source = path, name = name, target = target,
                  idle = mp.get_property('idle')}
    if target == 'keepers' then
        local folder = parent:gsub('[/\\]+$', ''):match('[^/\\]+$')
        if (windows and folder and folder:lower() or folder) == 'keepers' then
            return report('Already in keepers')
        end
        file.dir = utils.join_path(utils.join_path(parent, '..'), 'keepers')
        file.destination = utils.join_path(file.dir, name)
        if utils.file_info(file.destination) then return report('Already exists in keepers: ' .. name) end
    end

    pending = file
    -- Unload first so Windows releases the file, and keep mpv alive for end-file.
    mp.set_property('idle', 'yes')
    local ok, err = mp.commandv('playlist-play-index', 'none')
    if not ok then
        mp.set_property('idle', pending.idle)
        pending = nil
        report('Could not unload file', err)
    end
end

mp.register_script_message('keep-current-file', function() queue_move('keepers') end)
mp.register_script_message('trash-current-file', function() queue_move('Trash') end)

mp.register_event('end-file', function(event)
    if not pending or event.playlist_entry_id ~= pending.id then return end
    local file = pending
    pending = nil
    if event.reason == 'quit' then return end

    local action = file.target == 'Trash' and trash or move
    local moved, err = action(file)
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
        report('Moved to ' .. file.target .. ': ' .. file.name)
    else
        report('Could not move to ' .. file.target, err)
    end
    mp.set_property('idle', file.idle)
end)
