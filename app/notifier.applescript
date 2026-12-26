-- Shows one Mac notification for the dashboard. The dashboard starts it with the text to show.
-- Clicking the notification opens this app again without any text, and then it opens the session.

property appId : "com.local.claude-dashboard.notifier"

on run
	set noticeTitle to fromDashboard("NOTICE_TITLE")
	if noticeTitle is "" then
		openLatest()
	else
		do shell script "/usr/bin/defaults write " & appId & " link -string " & quoted form of fromDashboard("NOTICE_LINK")
		display notification fromDashboard("NOTICE_BODY") with title noticeTitle sound name "Glass"
		delay 1
	end if
end run

on openLatest()
	set link to ""
	try
		set link to do shell script "/usr/bin/defaults read " & appId & " link"
	end try
	if link starts with "claude://claude.ai/epitaxy/" then
		do shell script "/usr/bin/open " & quoted form of link
	else
		do shell script "/usr/bin/open -b com.local.claude-dashboard"
	end if
end openLatest

-- Read through the shell, because that keeps accents and curly quotes intact.
on fromDashboard(field)
	return do shell script "printf %s \"$" & field & "\""
end fromDashboard
