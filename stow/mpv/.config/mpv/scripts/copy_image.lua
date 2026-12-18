-- Ctrl+C (or uppercase C) copies the current image or video frame on Windows.
if mp.get_property('platform') ~= 'windows' then return end

local utils = require 'mp.utils'
local msg = require 'mp.msg'
local pending

local function report_error(text, detail)
    msg.error(text .. ': ' .. (detail or 'unknown error'))
    mp.osd_message(text)
end

local function copy_image()
    if pending then return end
    local temp = os.getenv('TEMP') or os.getenv('TMP')
    if not temp or temp == '' then
        return report_error('Could not copy image', 'no temporary directory')
    end

    -- screenshot-to-file uses the extension, so regular screenshots still use PNG.
    local path = utils.join_path(temp, ('mpv-clipboard-%d.jpg'):format(utils.getpid()))
    local ok, err = mp.commandv('no-osd', 'screenshot-to-file', path, 'video')
    if not ok then
        os.remove(path)
        return report_error('Could not capture image', err)
    end

    -- Pass the UTF-8 path without PowerShell quoting or code page issues.
    local hex = path:gsub('.', function(c) return ('%02x'):format(c:byte()) end)
    local command = ("$hex = '%s';\n"):format(hex) .. [=[
$ErrorActionPreference = 'Stop'
$bytes = for ($i = 0; $i -lt $hex.Length; $i += 2) {
    [Convert]::ToByte($hex.Substring($i, 2), 16)
}
$path = [Text.Encoding]::UTF8.GetString([byte[]]$bytes)
try {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $jpeg = [IO.MemoryStream]::new([IO.File]::ReadAllBytes($path))
    $bitmap = [Drawing.Bitmap]::new($jpeg)
    $data = [Windows.Forms.DataObject]::new()
    $data.SetData('JFIF', $false, $jpeg)
    $data.SetImage($bitmap)
    # Persist both formats after PowerShell exits; retry if the clipboard is busy.
    [Windows.Forms.Clipboard]::SetDataObject($data, $true, 5, 50)
} finally {
    if ($bitmap) { $bitmap.Dispose() }
    if ($jpeg) { $jpeg.Dispose() }
    [IO.File]::Delete($path)
}
]=]

    pending = true
    mp.command_native_async({
        name = 'subprocess',
        args = {'powershell.exe', '-NoProfile', '-NonInteractive', '-STA', '-Command', command},
        playback_only = false, capture_stderr = true,
    }, function(success, result, error_detail)
        pending = false
        os.remove(path) -- Fallback if PowerShell didn't start.
        if success and result.status == 0 then
            mp.osd_message('Image copied to clipboard')
        else
            local stderr = result and (result.stderr or ''):gsub('%s+$', '') or ''
            local detail = stderr ~= '' and stderr or (result and result.error_string)
            report_error('Could not copy image', detail or error_detail)
        end
    end)
end

-- mpv distinguishes uppercase and lowercase printable keys. Leave lowercase c
-- alone: input.conf uses it to toggle subtitles.
mp.add_key_binding('Ctrl+c', 'copy-image', copy_image)
mp.add_key_binding('Ctrl+C', 'copy-image-uppercase', copy_image)
mp.add_key_binding('C', 'copy-image-shift', copy_image)
