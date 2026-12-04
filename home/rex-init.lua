-- The docs list no default shortcut for these two actions.
rex.bind("cmd+c", "pane.copy")
rex.bind("cmd+v", "pane.paste")

-- Keys that type bytes into the focused terminal, so shells and editors see
-- the sequences they already understand.
local terminal = "com.superlogical.terminal"
local ESC = "\27"

local function send(data)
  return function()
    rex.block.call(terminal, "write", { data = data })
    return true
  end
end

-- Word motion: ESC b and ESC f move one word in readline and zle.
rex.bind("alt+left", send(ESC .. "b"))
rex.bind("alt+right", send(ESC .. "f"))

-- Claude Code inserts a newline on ESC + Return.
rex.bind("shift+enter", send(ESC .. "\r"))

-- ctrl+u deletes back to the start of the line.
rex.bind("cmd+backspace", send("\21"))

-- Home and End for the line, ctrl+Home and ctrl+End for the whole buffer.
rex.bind("cmd+left", send(ESC .. "[H"))
rex.bind("cmd+right", send(ESC .. "[F"))
rex.bind("cmd+up", send(ESC .. "[1;5H"))
rex.bind("cmd+down", send(ESC .. "[1;5F"))

-- ctrl+s saves in micro and nvim.
rex.bind("cmd+s", send("\19"))
