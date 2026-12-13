# Source this file for static radioctl command completion. Dynamic parameter
# names are available from radioctl config explain --json.
_radioctl_complete() {
    local current=${COMP_WORDS[COMP_CWORD]}
    local commands
    if (( COMP_CWORD == 1 )); then
        commands='--version find list caps info capabilities status config conformance rssi rx tx tx-policy scan stats subscribe daemon'
    elif [[ ${COMP_WORDS[1]} == config ]] && (( COMP_CWORD == 2 )); then
        commands='show explain get validate diff apply export set edit'
    elif [[ ${COMP_WORDS[1]} == daemon ]] && (( COMP_CWORD == 2 )); then
        commands='run status stop'
    else
        commands='--help --device --radio --json --direct --socket'
        case ${COMP_WORDS[1]} in
            rx|scan) commands+=' --visual' ;;
            stats) commands+=' --fresh --watch' ;;
            subscribe) commands+=' --seconds --once --prefix --log' ;;
            tx-policy) commands+=' --length --arm --confirm-rf-compliance --human' ;;
        esac
        case ${COMP_WORDS[1]} in
            rx|tx) commands+=' --tx-phy' ;;
        esac
        case ${COMP_WORDS[2]} in
            validate|diff|apply) commands+=' --profile' ;;
            explain|set|edit) commands+=' --modulation' ;;
        esac
        case ${COMP_WORDS[2]} in
            apply|set|edit) commands+=' --dry-run' ;;
        esac
        if [[ $current != -* ]]; then
            COMPREPLY=()
            return
        fi
    fi
    mapfile -t COMPREPLY < <(compgen -W "$commands" -- "$current")
}
complete -o default -F _radioctl_complete radioctl
