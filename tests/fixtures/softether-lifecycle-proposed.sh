#!/bin/sh
# Only fixed actions are supported. No arbitrary vpncmd commands or external hosts.
# Use vpncmd's stdin password prompt (its source reads stdin, not argv).
export LC_ALL=C
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
. /usr/share/libubox/jshn.sh

service_init=/etc/init.d/softethervpnserver
vpncmd=/usr/bin/vpncmd
run_timeout=/usr/bin/timeout
service_lock=/var/run/softether4-admin.service.lock
service_result=/var/run/softether4-admin.service.result

reply() {
	json_init
	json_add_boolean ok "$1"
	json_add_string message "$2"
	[ -z "${3-}" ] || json_add_string output "$3"
	json_dump
}

read_input() {
	local input
	IFS= read -r input || [ -n "$input" ] || return 1
	[ "${#input}" -le 4096 ] || return 1
	json_load "$input"
}

status() {
	local installed=0 running=0 enabled=0 busy=0 last=""
	[ -x "$service_init" ] && [ -x "$vpncmd" ] && installed=1
	pidof vpnserver >/dev/null 2>&1 && running=1
	[ "$installed" = 1 ] && "$service_init" enabled >/dev/null 2>&1 && enabled=1
	json_init
	json_add_boolean installed "$installed"
	json_add_boolean running "$running"
	json_add_boolean enabled "$enabled"
	[ -d "$service_lock" ] && busy=1
	json_add_boolean busy "$busy"
	if IFS= read -r last <"$service_result" 2>/dev/null; then
		case "$last" in applied|failed) json_add_string last_service_result "$last";; esac
	fi
	json_dump
}

service_action() {
	local action
	read_input || { reply 0 invalid_request; return; }
	json_get_var action action
	case "$action" in
		start|stop|restart|enable|disable) ;;
		*) reply 0 invalid_action; return ;;
	esac
	if [ ! -x "$service_init" ]; then reply 0 service_failed; return; fi
	case "$action" in
		enable|disable)
			# Only changes boot symlinks; do not wait behind vpnserver startup.
			if "$run_timeout" -k 1 4 "$service_init" "$action" </dev/null >/dev/null 2>&1; then
				reply 1 service_applied
			else
				reply 0 service_failed
			fi
			return
			;;
	esac
	# A cold v4 server start can take longer than the RPC deadline.
	# Keep exactly the same fixed helper and ACL; decouple only the long
	# lifecycle operations, and do not claim that a queued action succeeded.
	umask 077
	mkdir "$service_lock" || { reply 0 service_busy; return; }
	rm -f "$service_result"
	(
		trap 'rm -f "$service_lock/result"; rmdir "$service_lock"' EXIT
		trap 'exit 1' HUP INT TERM
		if "$run_timeout" -k 2 45 "$service_init" "$action"; then
			printf '%s\n' applied >"$service_lock/result"
		else
			printf '%s\n' failed >"$service_lock/result"
		fi
		mv -f "$service_lock/result" "$service_result"
	# Never allow a daemon descendant to retain RPC's stdin/stdout/stderr.
	) </dev/null >/dev/null 2>&1 &
	reply 1 service_queued
}

valid_id() {
	[ -n "$1" ] && [ "${#1}" -le 31 ] || return 1
	case "$1" in *[!A-Za-z0-9_.-]* | [-.]* ) return 1 ;; esac
}
valid_secret() {
	[ "${#1}" -ge 12 ] && [ "${#1}" -le 48 ] || return 1
	case "$1" in *[!A-Za-z0-9_@%+=.,!?-]* | -* ) return 1 ;; esac
}

# A subsequent read after an incorrect credential gets Ctrl-D, not an
# unlimited retry. No credential is passed as process arguments or exported.
call_cmd() {
	printf '%s\n\004' "$admin" |
		"$run_timeout" -k 1 6 "$vpncmd" "127.0.0.1:$port" /SERVER "$@"
}

manage_action() {
	local op port admin hub user secret line output hide
	read_input || { reply 0 invalid_request; return; }
	json_get_vars op port admin hub user secret
	case "$port" in ''|*[!0-9]*) reply 0 invalid_port; return;; esac
	[ "${#port}" -le 5 ] && [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || { reply 0 invalid_port; return; }
	case "$admin" in *[![:print:]]*) reply 0 invalid_password; return;; esac
	[ "${#admin}" -le 63 ] || { reply 0 invalid_password; return; }
	pidof vpnserver >/dev/null 2>&1 || { reply 0 service_stopped; return; }

	case "$op" in
		server_status) line=ServerStatusGet; hub= ;;
		listeners) line=ListenerList; hub= ;;
		hubs) line=HubList; hub= ;;
		users)
			valid_id "$hub" || { reply 0 invalid_name; return; }
			line=UserList ;;
		admin_password)
			valid_secret "$secret" || { reply 0 invalid_password; return; }
			line="ServerPasswordSet $secret"; hub=; hide=1 ;;
		create_hub)
			valid_id "$hub" || { reply 0 invalid_name; return; }
			valid_secret "$secret" || { reply 0 invalid_password; return; }
			line="HubCreate $hub /PASSWORD:$secret"; hub=; hide=1 ;;
		create_user)
			valid_id "$hub" && valid_id "$user" || { reply 0 invalid_name; return; }
			line="UserCreate $user /GROUP:none /REALNAME:none /NOTE:none"; hide=1 ;;
		user_password)
			valid_id "$hub" && valid_id "$user" || { reply 0 invalid_name; return; }
			valid_secret "$secret" || { reply 0 invalid_password; return; }
			line="UserPasswordSet $user /PASSWORD:$secret"; hide=1 ;;
		*) reply 0 invalid_action; return;;
	esac

	if [ -n "$hub" ]; then set -- "/ADMINHUB:$hub"; else set --; fi
	if [ "${hide-}" = 1 ]; then
		# vpncmd may echo an /IN line; never return or log it. /IN is needed
		# to send the new password without exposing it in the process list.
		umask 077
		tmp=$(mktemp -d /tmp/softether4-admin.XXXXXX) || { reply 0 local_error; return; }
		trap 'rm -f -- "$tmp/command"; rmdir -- "$tmp"' EXIT
		trap 'exit 1' HUP INT TERM
		if ! printf '%s\n' "$line" > "$tmp/command"; then reply 0 local_error; return; fi
		if call_cmd "$@" "/IN:$tmp/command" >/dev/null 2>&1; then
			reply 1 management_applied
		else
			reply 0 management_failed
		fi
	else
		umask 077
		tmp=$(mktemp -d /tmp/softether4-admin.XXXXXX) || { reply 0 local_error; return; }
		trap 'rm -f -- "$tmp/output"; rmdir -- "$tmp"' EXIT
		trap 'exit 1' HUP INT TERM
		if (ulimit -f 256; call_cmd "$@" /CMD "$line" > "$tmp/output" 2>/dev/null); then
			output=$(head -n 100 "$tmp/output")
			reply 1 management_read "$output"
		else
			reply 0 management_failed
		fi
	fi
}

case "$1:$2" in
	list:) printf '%s\n' '{"status":{},"service":{"action":""},"manage":{"op":"","port":"","admin":"","hub":"","user":"","secret":""}}';;
	call:status) status;;
	call:service) service_action;;
	call:manage) manage_action;;
	*) exit 1;;
esac
