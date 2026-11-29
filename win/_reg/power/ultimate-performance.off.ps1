# Switch back to Balanced (Windows default). The Ultimate Performance scheme is left in place.
# applies: immediate

powercfg -setactive 381b4222-f694-41f0-9685-ff5bb260df2e
if ($LASTEXITCODE) { exit $LASTEXITCODE }
powercfg /getactivescheme
exit $LASTEXITCODE
