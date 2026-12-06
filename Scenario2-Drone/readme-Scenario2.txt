Scenario 2 - Drone Wi-Fi disconnection
====================================

Script: drone_take_down.sh

Purpose
-------
This Bash script automates a Wi-Fi disconnection experiment in a cyber range.
It finds access points (APs) whose network names match configured text, then
sends broadcast deauthentication frames to those APs. These frames attempt to
disconnect associated Wi-Fi clients, such as a drone controller.

Matching is based on network names, not proof that an AP belongs to a
drone. Every matching AP found during the scan is included in the experiment.
The script does not guarantee that a drone lands or loses flight control;
its effect depends on the device, connection type, and Wi-Fi protections.

Required tools and environment
------------------------------
Use a Linux system with Bash, root privileges, and a physical Wi-Fi adapter
whose Linux driver supports both monitor mode and packet injection. The
adapter must support the frequency bands used by the lab devices. The scan
requests both 2.4 GHz and 5 GHz, but actual coverage depends on the hardware
and driver. An Ethernet adapter or a virtual NAT adapter cannot replace it.

For a Linux virtual machine, pass a compatible USB Wi-Fi adapter through to
the guest so it appears in "iw dev". This script is not a native Windows or
PowerShell script.

Tool/package          Purpose
--------------------  ------------------------------------------------------
bash                  Runs the script, including arrays and Bash conditionals.
aircrack-ng           Provides airmon-ng (monitor-mode setup), airodump-ng
                      (AP discovery), and aireplay-ng (deauthentication).
iw                    Lists wireless interfaces and their operating modes.
wireless-tools        Provides iwconfig, used to change the wireless channel.
awk, grep, sed        Parse scan output and prepare/filter network names.
coreutils             Provides utilities such as mktemp, tr, paste, basename,
                      dirname, cat, and sleep.
sudo                  Runs commands as root; unnecessary if already root.
systemd and           The final recovery command uses systemctl to restart
NetworkManager        the NetworkManager service.

On a Debian/Ubuntu/Kali system using apt, install the main packages with:

    sudo apt update
    sudo apt install aircrack-ng iw wireless-tools gawk grep sed coreutils

Bash and the basic utilities are normally already installed. Use a system
where NetworkManager is installed and manages networking, since the script's
recovery step assumes that service exists. Other network managers require
an appropriate change to the recovery command.

Useful checks before running:

    iw dev
    iw list
    systemctl status NetworkManager

"iw dev" shows interface names. In "iw list", check for "monitor" under
supported interface modes and for the required bands. Monitor-mode support
alone does not establish that packet injection works; confirm that capability
for the adapter and driver in the lab. "lsusb" (from usbutils) is also useful
for checking whether a USB adapter is visible, but is not required by the script.

The script explicitly checks for airmon-ng, airodump-ng, aireplay-ng, iw, and
iwconfig. It does not check every utility or the NetworkManager service in
advance.

Usage
-----
The current script file has Windows (CRLF) line endings. Before running it
on Linux, save it with Unix (LF) line endings in your editor, or convert the
Linux copy with sed:

    sed -i 's/\r$//' drone_take_down.sh

This avoids Bash errors caused by carriage returns. Run the following
commands from the directory containing the script:

    sudo bash ./drone_take_down.sh [interface] [SSID-list] [timeout]

Alternatively, make it executable and run it directly:

    chmod +x drone_take_down.sh
    sudo ./drone_take_down.sh wlan0 "LabDrone" 40

The filename is drone_take_down.sh; the older name "dronetakedown.sh" in the
script's opening comments refers to this same script.

All three arguments are optional and positional:

1. interface
   Wireless interface to use, for example wlan0. When omitted or empty, the
   script searches /sys/class/net for wireless interfaces. It prefers one
   already in monitor mode; otherwise it selects the first candidate found.
   Specify the interface explicitly when multiple adapters are attached.

2. SSID-list
   Comma-separated network-name substrings, for example "LabDrone,TestUAV".
   Matching is case-sensitive: "LabDrone" matches "LabDrone_01", but not
   "labdrone_01". Quote the whole argument if names contain spaces.

   The list is chosen in this order:
     - A nonempty second command-line argument.
     - A nonempty ssid_list.txt beside the script.
     - The built-in list: Drone,AMETA,UFO.

   To use a file, create ssid_list.txt with one substring per line, for example:

       LabDrone
       TestUAV

   Blank lines and Windows carriage returns are removed. Comments are not
   supported: a line beginning with # is treated as a search term. Commas
   separate terms and cannot represent a literal comma in a network name.
   Use simple, specific names for this lab; the matching code uses an awk
   regular expression and a simple comma-based CSV parser.

3. timeout
   Positive integer specifying the deauthentication-loop duration in seconds.
   The default is 40. Invalid or nonpositive values produce a warning and
   fall back to 40. This duration excludes setup, the scan, and recovery.
   Time is checked between complete passes over the AP list, so an ongoing
   pass may finish after the requested duration.

Examples for authorized lab devices:

    # Explicit interface, one matching substring, 40-second loop:
    sudo bash ./drone_take_down.sh wlan0 "LabDrone" 40

    # Explicit interface, multiple matching substrings, 20-second loop:
    sudo bash ./drone_take_down.sh wlan0 "LabDrone,TestUAV" 20

    # Auto-detect the interface but supply a specific matching substring:
    sudo bash ./drone_take_down.sh "" "LabDrone" 40

    # Use ssid_list.txt (or built-in names if absent) and a 20-second loop:
    sudo bash ./drone_take_down.sh wlan0 "" 20

Running with no arguments uses automatic interface detection, the file or
built-in SSID list, and the 40-second default. Check the matching list first
because a substring can select several APs.

How the script works
--------------------
1. Read configuration and check prerequisites.
   It resolves the SSID list and timeout, requires root, checks the five
   wireless commands, and selects an interface. Bash strict mode
   (set -euo pipefail) causes many command failures to stop execution.

2. Enable monitor mode.
   It looks for an existing interface named <interface>mon or wlan0mon.
   If neither exists, it runs "airmon-ng check kill" to stop interfering
   processes, then "airmon-ng start" on the selected interface. This can
   interrupt the host's normal Wi-Fi connection and networking services.
   Use a local console or separate management connection for the experiment.

3. Scan once for nearby APs.
   airodump-ng scans with --band abg for approximately six seconds and writes
   CSV output into a temporary directory. The script stops the scanner,
   prints the CSV, and uses awk to examine the AP section before "Station MAC".
   Matching rows are saved as BSSID,channel,ESSID in takedown.csv. BSSID is
   the AP's MAC address; ESSID is its network name.

4. Send deauthentication bursts.
   If any APs match, the script repeatedly walks through the saved list.
   For each AP, iwconfig selects its channel and aireplay-ng sends a broadcast
   deauthentication burst addressed to its BSSID. No individual client MAC
   address is selected. The current settings are ROUNDS=1, DEAUTH_COUNT=1,
   and SLEEP_BETWEEN=0; each visit invokes aireplay-ng with --deauth 1.
   These settings are defined in the script rather than command-line options.

   The scan is not repeated during this loop. Newly appearing APs or channel
   changes are therefore not discovered. If nothing matches, the script
   skips deauthentication and proceeds to recovery.

5. Restore networking on normal completion.
   It stops the selected monitor interface with airmon-ng and, if that
   succeeds, runs "systemctl restart NetworkManager".

Output, recovery, and known limitations
--------------------------------------
- The console shows configuration, scan CSV, matching APs, channel changes,
  and recovery progress. Most output from aireplay-ng and channel-setting
  commands is suppressed. A printed burst message is not confirmation that
  a client disconnected.

- Scan files are written under a directory created by mktemp -d, normally
  beneath /tmp, rather than into the script directory. Files include
  drone-scan-01.csv and takedown.csv. The script does not print the directory
  path or remove these files when it finishes.

- Monitor-interface discovery only recognizes <interface>mon and wlan0mon.
  Drivers that retain the original interface name or choose another name
  can cause detection to fail. Passing an existing monitor interface can
  also fail if its name does not match these candidates. Check "iw dev" and
  adjust MON_CANDIDATES in the script for the actual interface when needed.

- Cleanup is only at the end of the script; there is no exit/signal trap.
  A command error or Ctrl+C can leave monitor mode enabled or networking
  stopped. After checking the actual interface name with "iw dev", recover
  manually, for example:

      sudo airmon-ng stop wlan0mon
      sudo systemctl restart NetworkManager

  Replace wlan0mon with the monitor interface actually present. Also check
  for a remaining airodump-ng process if the scan was interrupted. Restart
  any other networking services stopped by airmon-ng as appropriate for the
  host; restarting NetworkManager alone does not restore every setup.

- A six-second scan can miss APs. Check that the device is transmitting,
  the name matches with the correct case, and the adapter supports its band.
  Protected management frames can prevent this type of deauthentication;
  non-Wi-Fi control links are outside the script's scope.
