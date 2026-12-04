# Tower Unite Rig Fitter
Fit rigs to the Tower Unite Workshop v3 rig and exports DAE.
Supporting Blender 5.0+

## Demo
![One-Click Usage Demo](https://raw.githubusercontent.com/UncleSkeleton/TowerUniteRigFitter/refs/heads/main/Example/Demo_AutoFit.gif)

## Installation
Download latest .zip from [releases](https://github.com/UncleSkeleton/TowerUniteRigFitter/releases)

In Blender, go to Edit > Preferences > Add-ons

Press the dropdown arrow in the top-right and "Install From Disk..."

Select the .zip you downloaded.

## Setup and Usage
Found in the Blender N-panel sidebar.

### One-Click Setup
Click "Fit Character" while your rig is selected to auto-rig.

*Note: Works best on armatures where bones have been renamed to match the TU rig.*

**OR**

### Manual Setup (Recommended)
While your armature is active selected, click "Manual Fitting".

You will see a list of bones, find and pair all the matching bones you can.

Click "Fit Character".

*Note: If you have unassigned bones, this plugin will work with what it is given and try to account for that. Extra bones (hair, eyes etc.) will be weighted automatically to a compatible parent.*

![Manual Setup Demo](https://raw.githubusercontent.com/UncleSkeleton/TowerUniteRigFitter/refs/heads/main/Example/Demo_ManualFit.gif)

## Features
- One-Click Setup
- Auto Fix Weighting and Auto Twists
- Head-Height Fix
- Bone Name Matching
- DAE Export

## Issues
Not working? Found a bug?
Make a [new issue](https://github.com/UncleSkeleton/TowerUniteRigFitter/issues).

## AI Disclosure
Developed with AI assisted coding tools.
Feel free to review the source code.
