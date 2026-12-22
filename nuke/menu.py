import nuke

nuke.menu("Nuke").addCommand("Matte QC/Check selected Read", "import matteqc_nuke; matteqc_nuke.check_selected()")
