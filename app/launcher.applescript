-- The "Claude Dashboard" app. Opening it starts the dashboard and shows the page.
-- Quitting it stops the dashboard. Build it with: sh app/build.sh

property folderPath : "@FOLDER@"
property portNumber : "@PORT@"
property serverPid : ""

on run
	set serverPid to ""
	showDashboard()
end run

-- Opening the app again while it's running just shows the page.
on reopen
	showDashboard()
end reopen

-- Every few seconds: if the dashboard has stopped, quit too.
on idle
	if serverPid is not "" and not isAlive(serverPid) then
		set serverPid to ""
		quit
	end if
	return 5
end idle

on quit
	if serverPid is not "" and isAlive(serverPid) then
		try
			do shell script "kill -TERM " & serverPid
			-- Give it time to stop any prompt it's still running.
			repeat 30 times
				if not isAlive(serverPid) then exit repeat
				delay 0.2
			end repeat
		end try
	end if
	set serverPid to ""
	continue quit
end quit

on showDashboard()
	set address to "http://127.0.0.1:" & portNumber
	if not isAnswering(address) then
		set serverPid to do shell script "cd " & quoted form of folderPath & " || exit 1; DASHBOARD_PORT=" & portNumber & " /usr/bin/python3 dashboard.py </dev/null >/dev/null 2>&1 & echo $!"
		repeat 40 times
			if isAnswering(address) then exit repeat
			if not isAlive(serverPid) then exit repeat
			delay 0.25
		end repeat
		if not isAnswering(address) then
			display alert "The dashboard couldn’t start." message "Another program may be using its address, or the folder may have moved: " & folderPath
			quit
			return
		end if
	else if serverPid is "" then
		-- Already running. If an earlier copy of this app left it behind, look after it again.
		set serverPid to do shell script "for p in $(/usr/sbin/lsof -nP -t -a -u $(id -u) -iTCP@127.0.0.1:" & portNumber & " -sTCP:LISTEN); do [ $(ps -o ppid= -p $p) -eq 1 ] && ps -o command= -p $p | grep -q dashboard.py && echo $p; done; true"
	end if
	open location address
	-- Started from Terminal or Claude: leave it to them, and don't stay in the Dock.
	if serverPid is "" then quit
end showDashboard

on isAnswering(address)
	try
		do shell script "/usr/bin/curl -s -m 5 " & address & "/ | grep -q '<title>Claude dashboard</title>'"
		return true
	on error
		return false
	end try
end isAnswering

on isAlive(pid)
	try
		do shell script "kill -0 " & pid
		return true
	on error
		return false
	end try
end isAlive
