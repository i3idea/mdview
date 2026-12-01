"""Names shared by the command and the resident process."""

import os

NAME = os.environ.get("MDVIEW_BUS_NAME", "io.github.i3idea.mdview")
PATH = "/io/github/i3idea/mdview"

INTERFACE = f"""
<node>
  <interface name="{NAME}">
    <method name="Open">
      <arg type="s" name="path" direction="in"/>
      <arg type="u" name="workspace" direction="in"/>
      <arg type="b" name="raised" direction="out"/>
      <arg type="s" name="title" direction="out"/>
    </method>
    <method name="Edit">
      <arg type="s" name="path" direction="in"/>
    </method>
    <method name="List">
      <arg type="a(ss)" name="windows" direction="out"/>
    </method>
  </interface>
</node>
"""
