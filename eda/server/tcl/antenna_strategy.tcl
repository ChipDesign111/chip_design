# Native geometry repair only. Never delete a diode or modify library rules.
proc eda_apply_antenna_strategy {} {
    global eda_antenna_repair_strategy
    set allow [expr {$eda_antenna_repair_strategy ne "native_jumpers_first"}]
    setNanoRouteMode -routeInsertAntennaDiode $allow -drouteFixAntenna true
    set actual [expr {[getNanoRouteMode -routeInsertAntennaDiode] ? 1 : 0}]
    if {$actual != $allow || ![getNanoRouteMode -drouteFixAntenna]} {
        error "Native antenna repair strategy readback mismatch"
    }
    puts "EDA_NATIVE_ANTENNA strategy=$eda_antenna_repair_strategy initial_diodes=$allow jumping=true"
}

proc eda_antenna_nets {report} {
    set fd [open $report r];set txt [read $fd];close $fd
    if {[string first "No Violations Found" $txt] >= 0} {return {}}
    set nets {}
    foreach line [split $txt "\n"] {
        if {[regexp {^(\S+) \([0-9]+\)$} [string trimright $line] -> net]} {lappend nets $net}
    }
    set nets [lsort -unique $nets]
    if {![regexp {Number of nets violated:\s+([0-9]+)} $txt -> count] || [llength $nets] != $count} {
        error "Unrecognized native antenna report/net-count mismatch: $report"
    }
    return $nets
}

proc eda_native_antenna_repair {prefix} {
    file mkdir [file dirname $prefix]
    set selected_mode [getNanoRouteMode -routeSelectedNetOnly]
    set code [catch {
        set attempt 0
        # First prefer native layer jumping. Only remaining independently
        # reported violations may receive native diode fallback.
        foreach allow {false false true} {
            set report ${prefix}_${attempt}.rpt
            verifyProcessAntenna -report $report
            set nets [eda_antenna_nets $report]
            if {[llength $nets] == 0} {break}
            setNanoRouteMode -routeInsertAntennaDiode $allow -drouteFixAntenna true
            puts "EDA_NATIVE_ANTENNA_REPAIR attempt=$attempt allow_diodes=$allow nets=$nets"
            deselectAll
            foreach net $nets {selectNet $net}
            detailRoute -select
            deselectAll
            incr attempt
        }
        verifyProcessAntenna -report ${prefix}_final.rpt
        if {[llength [eda_antenna_nets ${prefix}_final.rpt]] > 0} {
            # NanoRoute's automatic diode insertion can leave a macro input
            # unprotected. Attach a native diode only to pins still named in
            # the independent report, then legalize and route its real wire.
            set fd [open ${prefix}_final.rpt r];set text [read $fd];close $fd
            set pins {}
            foreach line [split $text "\n"] {
                if {[regexp {^\s+(\S+)\s+\([^)]+\)\s+(\S+)\s*$} $line -> inst pin]} {
                    lappend pins [list $inst $pin]
                }
            }
            set pins [lsort -unique $pins]
            if {[llength $pins] == 0 || [llength $pins] > 32} {
                error "Unrecognized/excessive residual antenna pins: ${prefix}_final.rpt"
            }
            global antenna_cell
            if {[llength $antenna_cell] != 1} {error "Expected one native antenna diode master"}
            foreach pin $pins {
                puts "EDA_NATIVE_ANTENNA_PIN_DIODE pin=$pin master=$antenna_cell"
                attachDiode -diodeCell [lindex $antenna_cell 0] -pin $pin -prefix EDA_ANT_FIX
            }
            refinePlace -preserveRouting true
            ecoRoute
            verifyProcessAntenna -report ${prefix}_pin_diodes.rpt
            if {[llength [eda_antenna_nets ${prefix}_pin_diodes.rpt]] > 0} {
                # Connecting a diode alone can preserve the original long
                # metal segment. Rebuild only the remaining reported nets,
                # preferring the layer above each actual violating layer.
                set fd [open ${prefix}_pin_diodes.rpt r];set text [read $fd];close $fd
                set layers [dict create];set net {}
                foreach line [split $text "\n"] {
                    if {[regexp {^(\S+) \([0-9]+\)$} [string trimright $line] -> name]} {set net $name}
                    if {[regexp {^\[[0-9]+\]\s+METAL([0-9]+):} $line -> layer]} {
                        if {$net eq {}} {error "Antenna layer without named net"}
                        set bottom [expr {$layer+1}]
                        if {![dict exists $layers $net] || $bottom > [dict get $layers $net]} {dict set layers $net $bottom}
                    }
                }
                set residual [eda_antenna_nets ${prefix}_pin_diodes.rpt]
                if {[lsort [dict keys $layers]] ne [lsort $residual]} {error "Unrecognized residual antenna layer report"}
                foreach net $residual {
                    set bottom [dict get $layers $net]
                    if {$bottom > 6} {error "No higher routing layer for antenna net $net"}
                    puts "EDA_NATIVE_ANTENNA_REBUILD net=$net bottom=$bottom top=6"
                    setAttribute -net $net -bottom_preferred_routing_layer $bottom -top_preferred_routing_layer 6 -preferred_routing_layer_effort high
                    deselectAll
                    editSelect -net $net
                    editDelete -selected -type Regular
                }
                deselectAll
                foreach net $residual {selectNet $net}
                setNanoRouteMode -routeSelectedNetOnly true
                routeDesign
                setNanoRouteMode -routeSelectedNetOnly $selected_mode
                deselectAll
                ecoRoute
                verifyProcessAntenna -report ${prefix}_rebuilt.rpt
                if {[llength [eda_antenna_nets ${prefix}_rebuilt.rpt]] > 0} {
                    error "Native layer rebuilding did not repair antenna: ${prefix}_rebuilt.rpt"
                }
            }
        }
    } result options]
    deselectAll
    setNanoRouteMode -routeSelectedNetOnly $selected_mode
    eda_apply_antenna_strategy
    return -options $options $result
}
