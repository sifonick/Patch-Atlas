// =====================================================================================
//  Patch Atlas Studio - offline mission for the blank "pa_studio" world.
//
//  On its own: drops you on a flat, plain, empty floor with fixed daylight and no weather,
//  for screenshots or testing builds.
//
//  Capture mode: if %LOCALAPPDATA%\DayZ\pa_studio_list.txt exists (made by the Patch Atlas
//  capture tool), it shows every object in that list one at a time, framed by a camera,
//  and waits for the capture tool to take each picture before moving on.
//
//  Files it uses in the profile folder ($profile: = %LOCALAPPDATA%\DayZ):
//    pa_studio_list.txt   in:  one object per line:  id|class name or p3d path
//    pa_studio_ready.txt  out: seq|id|spawn|status|camera distance   (object is on screen)
//    pa_studio_done.txt   in:  seq                                   (picture taken)
//    pa_studio_log.txt    out: progress and problems
// =====================================================================================

// ---- settings you can change ----
const int   PAS_HOUR       = 13;      // time of day for lighting
const float PAS_OVERCAST   = 0.2;     // 0 = clear sky, 1 = fully overcast (softer shadows, more haze)
const float PAS_DECAL_OVERCAST = 0.2;  // decal mode: same light as everything else (0.7 turned the background grey)
const float PAS_DECAL_YAW  = 125.0;   // decal mode camera: 90 degrees left of PAS_YAW, so the sun lights decals from the side
                                      // instead of straight on (which washed them out); try 305 for the other side
const float PAS_YAW        = 215.0;   // camera angle around the object, degrees (215 = front-left; 35 = back-right)
const int   PAS_VIEWS      = 2;       // pictures per object, spread evenly around it (2 = front-left and back-right)
const float PAS_PITCH      = 22.0;    // camera height angle, degrees above the object
const float PAS_FLAT_PITCH = 26.0;    // angle for flat pieces (roads, decals, wires); steeper and the camera sees the black bottom of the sky
const float PAS_FOV        = 0.60;    // camera field of view, radians
const float PAS_MARGIN     = 1.10;    // space around the object (1 = touching the edges)
const float PAS_SETTLE     = 1.2;     // seconds to let the object load before signalling
const float PAS_CREATURE_FREEZE = 0.6; // seconds an animal moves before it's frozen (its pose has to be set first)
const float PAS_ZOOM_SETTLE = 3.0;    // after zooming in on a small object: time for its sharper textures to load
const float PAS_MIN_CAM_DIST = 0.35;  // closest the camera goes when zooming in
const float PAS_DECAL_SETTLE = 3.0;   // decal mode: longer, slower PCs were photographing decals before their paint loaded
const float PAS_TIMEOUT    = 90.0;    // seconds to wait for the capture tool before moving on
const float PAS_CENTRE     = 2560.0;  // middle of the 5120 m world
const string PAS_FLOOR_P3D = "dz\\water_sakhal\\ice_sea\\ice_sea_square_box_50m.p3d";  // StaticObj_Ice_Sea_Square_Box_50m, tiled as the floor
const float PAS_FLOOR_SCALE  = 1.0;    // 50 x 50 m blocks
const float PAS_FLOOR_RADIUS = 160.0;  // free mode: metres of floor around the player
const float PAS_BOX_SCALE    = 4.0;    // capture floor: ice blocks x4 (200 m each), about 2 km across
const float PAS_BOX_LIFT     = 60.0;   // capture floor this far above the terrain
const bool  PAS_USE_FLOOR    = false;  // false: objects float in plain grey sky, no floor at all
// Each object gets its own spot, so anything the game fails to delete afterwards (it happens
// with some model-only objects, e.g. water pieces) is far out of shot instead of in the next
// picture. Spots run sideways to the camera's view and stack upwards: 15 across x 6 high.
const bool  PAS_SPREAD       = false;  // off: the other spots show the studio floor and its edge
const float PAS_SLOT_GAP     = 250.0;  // metres between spots, sideways
const float PAS_LEVEL_GAP    = 400.0;  // metres between spots, upwards
const int   PAS_SLOTS_ACROSS = 15;
const int   PAS_LEVELS       = 6;
// Decal mode (pa_studio_mode.txt says "decal", made by make_capture_list.py --decals): decals
// show from one side only, so each one is turned to face the camera, first one face then the
// other; whichever face is see-through comes back blank and is dropped.
// Decals that aren't walls themselves are photographed on a plain concrete wall sized to fit
// (see-through paint only shows up on a surface). Three pictures each: the wall alone, side 1 and
// side 2; capture.py compares them with the bare wall and keeps side 1, or side 2 if only that shows.
const bool  PAS_DECAL_WALL   = true;
const float PAS_GROUND_PITCH = 26.0;   // ground decals (road, runway) without "nolc" only draw on terrain, which the studio
                                       // map doesn't show: the painted ones come out blank (and keep their old pictures),
                                       // the solid ones (manholes, panels) are photographed lying flat from this angle
                                       // (steeper and the camera sees the dark bottom of the sky). "nolc" (no land
                                       // contact) decals draw on anything, so they go on the wall like the rest.
const float PAS_WALL_MARGIN  = 1.25;   // wall size compared to the decal
const float PAS_WALL_GAP     = 0.03;   // metres between the decal's back and the wall
const float PAS_WALL_MIN_SCALE = 0.5;  // walls shrunk further than this came out dark (school sign at 0.27)
const float PAS_WALL_MAX_SCALE = 1.0;  // bigger than this on the small 4 m wall: use the long 8 m wall instead
const bool  PAS_WALL_LONG_ONLY = true;  // true: always the long 8 m wall, decal in the middle; false: small 4 m wall when it fits

class CustomMission: MissionGameplay
{
	protected Camera m_PasCamera;
	protected Object m_PasObject;
	protected ref array<string> m_PasIds;
	protected ref array<string> m_PasSpawns;
	protected ref array<string> m_PasAlt;
	protected ref array<int> m_PasAxis;   // decal mode: which model axis is the face (from the catalogue), -1 = work it out
	protected ref map<string, string> m_PasModelClasses;
	protected int m_PasIndex;
	protected int m_PasSeq;
	protected int m_PasState;          // 0 idle, 1 next object, 2 settling, 3 waiting for picture, 4 finished
	protected float m_PasTimer;
	protected bool m_PasStarted;
	protected float m_PasLastDistance;
	protected float m_PasAliveTimer;
	protected float m_PasStartDelay;
	protected int m_PasView;             // which picture of the current object
	protected vector m_PasMin;           // current object's box and centre, for framing each view
	protected vector m_PasMax;
	protected vector m_PasTarget;
	protected float m_PasGroundY;
	protected vector m_PasBoxCentre;     // objects are photographed floating at this point
	protected float m_PasBoxFloor;       // height of the box floor
	protected vector m_PasMid;           // where the current object's box centre is placed
	protected bool m_PasDecal;           // decal mode: turn each object to face the camera
	protected bool m_PasBackdrop;        // decal mode: this decal goes on a wall (see PAS_DECAL_WALL)
	protected Object m_PasWall;          // that wall
	protected Object m_PasTwin;          // second copy of the decal, for the both-sides picture
	protected vector m_PasShift;         // decal mode: sideways offset from m_PasMid
	protected float m_PasDecalW;         // decal's size on screen (metres) and how far its back is behind m_PasMid
	protected float m_PasDecalH;
	protected float m_PasDecalBack;
	protected vector m_PasCamF;          // decal camera: forward, screen right, screen up
	protected vector m_PasCamR;
	protected vector m_PasCamU;
	protected float m_PasZoom;           // how much the camera is zoomed in on the current view (1 = not)
	protected float m_PasZoomAsk;        // zoom the capture tool asked for (small objects)
	protected float m_PasFovZoom;        // the part of the zoom done by narrowing the view (the rest: moving closer)
	protected float m_PasLastYaw;        // the angle the current view was framed from
	protected bool m_PasCreature;        // an animal or zombie: stood on the ground, frozen once its pose is set
	protected bool m_PasFrozen;
	protected bool m_PasHoldTransport;
	protected vector m_PasTransportPose[4];
	protected bool m_PasFlat;            // decal mode: this decal lies on the ground (face up)
	protected bool m_PasGround;          // decal mode: a ground decal without "nolc": only draws on real terrain, so it's
	                                     // laid on the studio map's ground instead of on a wall
	protected vector m_PasBX;            // the backdrop's right, up-the-picture and into-it directions
	protected vector m_PasBY;
	protected vector m_PasBN;
	protected Object m_PasFrameObj;      // what the camera frames (the object, or its wall)
	protected vector m_PasFrameMin;
	protected vector m_PasFrameMax;

	void CustomMission()
	{
		m_PasIds = new array<string>;
		m_PasSpawns = new array<string>;
		m_PasAlt = new array<string>;
		m_PasAxis = new array<int>;
		m_PasState = 0;
	}

	override void OnUpdate(float timeslice)
	{
		super.OnUpdate(timeslice);
		if (!m_PasStarted)
		{
			// Give the game a few seconds to finish loading before taking over the camera:
			// switching to the studio camera in the very first frames crashes DayZ.
			m_PasStartDelay += timeslice;
			if (m_PasStartDelay < 4.0)
				return;
			m_PasStarted = true;
			PasSetupLook();
			PasBuildBox();
			PasKeepPlayerAlive();
			PasLoadList();
			return;
		}
		m_PasAliveTimer += timeslice;
		if (m_PasAliveTimer > 20)
		{
			m_PasAliveTimer = 0;
			PasKeepPlayerAlive();
		}
		// While capturing, hide everything on screen, crosshair included.
		if (m_PasState >= 1 && m_PasState <= 3 && m_HudRootWidget)
			m_HudRootWidget.Show(false);
		PasTick(timeslice);
	}

	// ---- environment ----
	void PasSetupLook()
	{
		World world = GetGame().GetWorld();
		world.SetDate(2026, 6, 15, PAS_HOUR, 0);
		world.SetViewDistance(4000);
		world.SetObjectViewDistance(4000);
		world.SetPreferredViewDistance(4000);

		PasClearWeather();
	}

	void PasClearWeather()
	{
		Weather weather = GetGame().GetWeather();
		weather.MissionWeather(true);
		float overcast = PAS_OVERCAST;
		if (m_PasDecal)
			overcast = PAS_DECAL_OVERCAST;
		weather.GetOvercast().Set(overcast, 0, 0);
		weather.GetRain().Set(0, 0, 0);
		weather.GetFog().Set(0, 0, 0);
		weather.GetSnowfall().Set(0, 0, 0);
		weather.SetDynVolFogDistanceDensity(0, 0);
		weather.SetDynVolFogHeightDensity(0, 0);
		weather.SetWindMaximumSpeed(0);
		weather.SetStorm(0, 1, 1);
	}

	void PasHideHud()
	{
		Hud hud = GetHud();
		if (!hud)
			return;
		hud.Show(false);
		hud.ShowQuickBar(false);
		hud.ShowQuickbarPlayer(false);
		hud.ShowQuickbarUI(false);
		hud.ShowHudUI(false);
		hud.ShowHud(false);
		hud.ShowHudPlayer(false);
	}

	void PasKeepTime()
	{
		GetGame().GetWorld().SetDate(2026, 6, 15, PAS_HOUR, 0);
		PasClearWeather();
	}

	// Keep the character alive for long runs: no hunger, thirst or temperature, full health.
	void PasKeepPlayerAlive()
	{
		PlayerBase player = PlayerBase.Cast(GetGame().GetPlayer());
		if (!player)
			return;
		player.SetAllowDamage(false);
		if (player.GetModifiersManager())
			player.GetModifiersManager().SetModifiers(false);
		player.GetStatWater().Set(player.GetStatWater().GetMax());
		player.GetStatEnergy().Set(player.GetStatEnergy().GetMax());
		player.SetHealthMax("", "");
		player.SetHealthMax("", "Blood");
		player.SetHealthMax("", "Shock");
	}

	// ---- capture list ----
	void PasLoadList()
	{
		string path = "$profile:pa_studio_list.txt";
		if (!FileExist(path))
		{
			PasLog("No pa_studio_list.txt: studio mode only.");
			PasSpawnTestObjects();
			return;
		}
		// If the game crashed last time, the object it was showing is still in pa_studio_current.txt:
		// add it to pa_studio_crashed.txt so it's never tried again.
		string current = "$profile:pa_studio_current.txt";
		string crashedPath = "$profile:pa_studio_crashed.txt";
		if (FileExist(current))
		{
			FileHandle ch = OpenFile(current, FileMode.READ);
			string bad;
			if (ch != 0)
			{
				FGets(ch, bad);
				CloseFile(ch);
			}
			bad.TrimInPlace();
			if (bad != "")
			{
				FileHandle ca = OpenFile(crashedPath, FileMode.APPEND);
				if (ca != 0)
				{
					FPrintln(ca, bad);
					CloseFile(ca);
				}
				PasLog("The game crashed last time on " + bad + ": skipping it from now on.");
			}
			DeleteFile(current);
		}
		map<string, bool> crashed = new map<string, bool>;
		if (FileExist(crashedPath))
		{
			FileHandle cr = OpenFile(crashedPath, FileMode.READ);
			string cl;
			if (cr != 0)
			{
				while (FGets(cr, cl) > 0)
				{
					cl.TrimInPlace();
					cl.ToLower();
					if (cl != "")
						crashed.Set(cl, true);
				}
				CloseFile(cr);
			}
		}

		FileHandle fh = OpenFile(path, FileMode.READ);
		if (fh == 0)
		{
			PasLog("Could not open pa_studio_list.txt");
			return;
		}
		string line;
		int skipped = 0;
		while (FGets(fh, line) > 0)
		{
			line.TrimInPlace();
			int bar = line.IndexOf("|");
			if (bar > 0)
			{
				string sp = line.Substring(bar + 1, line.Length() - bar - 1);
				string alt = "";
                int sep = sp.IndexOf("|");
                if (sep > 0)
                {
                    alt = sp.Substring(sep + 1, sp.Length() - sep - 1);
                    sp = sp.Substring(0, sep);
                }
                // optional 4th field: id|spawn|alt|face axis (decal mode)
                int faceAxis = -1;
                int sep2 = alt.IndexOf("|");
                if (sep2 >= 0)
                {
                    string axisText = alt.Substring(sep2 + 1, alt.Length() - sep2 - 1);
                    alt = alt.Substring(0, sep2);
                    if (axisText != "")
                        faceAxis = axisText.ToInt();
                }
                string key = sp;
				key.ToLower();
				if (crashed.Contains(key))
				{
					skipped++;
					continue;
				}
				m_PasIds.Insert(line.Substring(0, bar));
				m_PasSpawns.Insert(sp);
				m_PasAlt.Insert(alt);
				m_PasAxis.Insert(faceAxis);
			}
		}
		CloseFile(fh);
		if (skipped > 0)
			PasLog("Skipped " + skipped.ToString() + " objects that crashed the game before.");
		DeleteFile("$profile:pa_studio_done.txt");
		DeleteFile("$profile:pa_studio_ready.txt");
		PasLog("Loaded " + m_PasIds.Count().ToString() + " objects to capture.");
		m_PasDecal = false;
		string modePath = "$profile:pa_studio_mode.txt";
		if (FileExist(modePath))
		{
			FileHandle mh = OpenFile(modePath, FileMode.READ);
			string mode;
			if (mh != 0)
			{
				FGets(mh, mode);
				CloseFile(mh);
			}
			mode.TrimInPlace();
			mode.ToLower();
			m_PasDecal = mode == "decal";
			if (m_PasDecal)
				PasLog("Decal mode: each decal is turned to face the camera.");
		}
		if (m_PasIds.Count() == 0)
		{
			PasSpawnTestObjects();
			return;
		}

		PasLog("step: hiding HUD");
		PasHideHud();
		PasLog("step: creating camera");

		vector camStart = Vector(PAS_CENTRE, GetGame().SurfaceY(PAS_CENTRE, PAS_CENTRE) + 5, PAS_CENTRE - 20);
		m_PasCamera = Camera.Cast(GetGame().CreateObject("staticcamera", camStart, true));
		if (!m_PasCamera)
		{
			PasLog("Could not create the studio camera.");
			return;
		}
		PasLog("step: camera on");
		m_PasCamera.SetActive(true);
		m_PasCamera.SetFOV(PAS_FOV);
		m_PasCamera.SetNearPlane(0.05);
		PasLog("step: camera ready");
		m_PasIndex = 0;
		m_PasState = 1;
	}

	// ---- free mode: a few reference objects in front of the player, to check the floor ----
	void PasSpawnTestObjects()
	{
		PlayerBase player = PlayerBase.Cast(GetGame().GetPlayer());
		if (!player)
			return;
		vector p = player.GetPosition();
		float ground = GetGame().SurfaceY(p[0], p[2] + 5);
		PasLog("Player at " + p.ToString() + ", ground height ahead " + ground.ToString());
		PasBuildFloor(p[0], p[2], 80);
		Object barrel = GetGame().CreateObjectEx("Barrel_Green", Vector(p[0] - 1.5, ground, p[2] + 5), ECE_SETUP | ECE_CREATEPHYSICS | ECE_NOLIFETIME, RF_IGNORE);
		// standing on the floor
		Object shack = GetGame().CreateObjectEx("Land_Misc_FeedShack", Vector(p[0] + 3, ground, p[2] + 9), ECE_SETUP | ECE_CREATEPHYSICS | ECE_NOLIFETIME, RF_IGNORE);
		if (!barrel)
			PasLog("Test barrel did not spawn");
		if (!shack)
			PasLog("Test shed did not spawn");
	}

	// ---- the floor: the terrain itself isn't drawn, so lay concrete slabs on it ----
	// ---- capture floor: a wide ice floor raised above the terrain. Each object floats well above
	// it, so where its model origin is doesn't matter and it never sinks into anything; behind
	// the object the camera only sees ice.
	void PasBuildBox()
	{
		float ground = GetGame().SurfaceY(PAS_CENTRE, PAS_CENTRE);
		m_PasBoxFloor = ground + PAS_BOX_LIFT;
		m_PasBoxCentre = Vector(PAS_CENTRE, m_PasBoxFloor + 20, PAS_CENTRE);
		if (PAS_USE_FLOOR)
			PasBuildFloor(PAS_CENTRE, PAS_CENTRE, 1100, PAS_BOX_SCALE, PAS_BOX_LIFT);
		PasLog("Capture floor at " + m_PasBoxFloor.ToString());
	}

	void PasBuildFloor(float cx, float cz, float radius, float scale = 1.0, float lift = 0)
	{
		float ground = GetGame().SurfaceY(cx, cz) + lift;
		PasLog("Floor: start at " + cx.ToString() + ", " + cz.ToString());
		// Measure one block well below the floor, out of sight. (A static block can't be
		// moved once placed: moving it left a block sticking 1 m up through the middle.)
		Object first = GetGame().CreateStaticObjectUsingP3D(PAS_FLOOR_P3D, Vector(cx, ground - 300, cz), vector.Zero, scale, true);
		if (!first)
		{
			PasLog("Floor slab did not spawn: " + PAS_FLOOR_P3D);
			return;
		}
		vector mm[2];
		first.ClippingInfo(mm);
		PasLog("Floor: slab box " + mm[0].ToString() + " " + mm[1].ToString());
		// slab size (scaled); keep it sane whatever the box says
		// blocks overlap by 10 cm so no sky shows through the joins
		float sx = Math.Clamp((mm[1][0] - mm[0][0]) * scale, 5, 1000) - 0.1;
		float sz = Math.Clamp((mm[1][2] - mm[0][2]) * scale, 5, 1000) - 0.1;
		float top = Math.Clamp(mm[1][1] * scale, -5, 5);
		int nx = Math.Clamp(Math.Ceil(radius / sx), 1, 12);
		int nz = Math.Clamp(Math.Ceil(radius / sz), 1, 12);
		int count = 0;
		for (int ix = -nx; ix <= nx; ix++)
		{
			for (int iz = -nz; iz <= nz; iz++)
			{
				// every other column 1 cm lower, so overlapping edges don't flicker
				float dip = 0;
				if ((ix & 1) != 0)
					dip = -0.01;
				vector pos = Vector(cx + ix * sx, ground - top + dip, cz + iz * sz);
				if (GetGame().CreateStaticObjectUsingP3D(PAS_FLOOR_P3D, pos, vector.Zero, scale, true))
					count++;
			}
		}
		PasLog("Floor: " + count.ToString() + " slabs of " + sx.ToString() + " x " + sz.ToString() + " m, top " + top.ToString());
	}

	// ---- one step per frame ----
	void PasTick(float dt)
	{
		// Physics can initialise after spawning, so keep the pose through both
		// the settle period and the Python capture/zoom handshake.
		if (m_PasState == 2 || m_PasState == 3)
			PasKeepTransportPose();

		if (m_PasState == 1)
		{
			if (m_PasIndex >= m_PasIds.Count())
			{
				PasFinish();
				return;
			}
			if (m_PasIndex == 0)
				PasLog("step: first tick");
			PasKeepTime();
			PasHideHud();
			m_PasView = 0;
			m_PasZoom = 1;
			m_PasZoomAsk = 0;
			if (m_PasIndex < 3)
				PasLog("step: showing " + m_PasSpawns[m_PasIndex]);
			PasMarkCurrent(m_PasSpawns[m_PasIndex]);
			PasShowObject(m_PasSpawns[m_PasIndex]);
			if (m_PasIndex < 3)
				PasLog("step: shown");
			m_PasTimer = 0;
			m_PasState = 2;
			return;
		}
		if (m_PasState == 2)
		{
			m_PasTimer += dt;
			float settle = PAS_SETTLE;
			if (m_PasDecal)
				settle = PAS_DECAL_SETTLE;
			// animals and zombies: frozen once the game has worked out their pose (switching the
			// simulation off at once left their body parts scattered), so they don't wander off
			if (m_PasCreature && !m_PasFrozen && m_PasTimer >= PAS_CREATURE_FREEZE && m_PasObject)
			{
				EntityAI creature = EntityAI.Cast(m_PasObject);
				if (creature)
					creature.DisableSimulation(true);
				m_PasFrozen = true;
			}
			if (m_PasTimer >= settle)
			{
				m_PasSeq++;
				PasSignalReady();
				m_PasTimer = 0;
				m_PasState = 3;
			}
			return;
		}
		if (m_PasState == 3)
		{
			m_PasTimer += dt;
			if (PasPictureTaken() || m_PasTimer > PAS_TIMEOUT)
			{
				if (m_PasTimer > PAS_TIMEOUT)
					PasLog("Timed out waiting for the capture tool on " + m_PasSpawns[m_PasIndex]);
				if (m_PasObject && m_PasZoomAsk > 1 && m_PasZoom <= 1 && m_PasTimer <= PAS_TIMEOUT)
				{
					// small object: zoom in and take this view again
					m_PasZoom = Math.Min(m_PasZoomAsk, 8.0);
					m_PasZoomAsk = 0;
					PasFrame(m_PasLastYaw);
					PasLog("Zoom x" + m_PasZoom.ToString() + " on " + m_PasSpawns[m_PasIndex] + " (camera " + m_PasLastDistance.ToString() + " m away)");
					m_PasTimer = PAS_SETTLE - PAS_ZOOM_SETTLE;   // longer: let the sharper textures load
					m_PasState = 2;
					return;
				}
				m_PasZoomAsk = 0;
				m_PasZoom = 1;
				if (m_PasObject && m_PasView + 1 < PasViews())
				{
					// same object from the next side
					m_PasView++;
					if (m_PasDecal)
					{
						PasDecalView(m_PasView);
					}
					else
					{
						PasFrame(PAS_YAW + 360.0 * m_PasView / PAS_VIEWS);
					}
					m_PasTimer = 0;
					m_PasState = 2;
					return;
				}
				PasRemoveObject();
				m_PasIndex++;
				m_PasState = 1;
			}
		}
	}


    string PasModelKey(string path)
    {
        path.Replace("\\", "/");
        path.ToLower();
        if (path.IndexOf("/") == 0)
            path = path.Substring(1, path.Length() - 1);
        return path;
    }

    void PasIndexClasses(string root)
    {
        int count = GetGame().ConfigGetChildrenCount(root);
        for (int i = 0; i < count; i++)
        {
            string cls, model;
            GetGame().ConfigGetChildName(root, i, cls);
            string cfg = root + " " + cls;
            if (GetGame().ConfigGetInt(cfg + " scope") != 2)
                continue;
            GetGame().ConfigGetText(cfg + " model", model);
            if (model == "")
                continue;
            string key = PasModelKey(model);
            if (!m_PasModelClasses.Contains(key))
                m_PasModelClasses.Set(key, cls);
        }
    }

    Object PasTryType(string cls, vector pos, int flags)
    {
        if (cls == "")
            return null;
        if (!GetGame().ConfigIsExisting("CfgVehicles " + cls) && !GetGame().ConfigIsExisting("CfgWeapons " + cls) && !GetGame().ConfigIsExisting("CfgMagazines " + cls))
            return null;
        Object obj = GetGame().CreateObjectEx(cls, pos, flags, RF_IGNORE);
        if (obj)
            PasLog("Class fallback: " + m_PasSpawns[m_PasIndex] + " -> " + cls);
        return obj;
    }

    void PasEnsureModelClassIndex()
    {
        if (m_PasModelClasses)
            return;
        m_PasModelClasses = new map<string, string>;
        PasIndexClasses("CfgVehicles");
        PasIndexClasses("CfgWeapons");
        PasIndexClasses("CfgMagazines");
    }

    Transport PasTryStudioTransport(string cls, vector pos, int flags)
    {
        if (cls == "")
            return null;
        string cfg = "CfgVehicles " + cls;
        if (!GetGame().ConfigIsExisting(cfg) || GetGame().ConfigGetInt(cfg + " scope") != 2)
            return null;
        Object candidate = GetGame().CreateObjectEx(cls, pos, flags, RF_IGNORE);
        if (!candidate)
            return null;
        Transport vehicle = Transport.Cast(candidate);
        if (!vehicle)
            GetGame().ObjectDelete(candidate);
        return vehicle;
    }

    Transport PasSpawnVehicleModel(string modelKey, vector pos, int flags)
    {
        // Prefer the catalogue's explicit class, then the model's own class name.
        // This preserves colour variants when their config shares a base model.
        string alt = m_PasAlt[m_PasIndex];
        Transport vehicle = PasTryStudioTransport(alt, pos, flags);
        if (vehicle)
            return vehicle;

        TStringArray parts = new TStringArray;
        modelKey.Split("/", parts);
        if (parts.Count() == 0)
            return null;
        string stem = parts[parts.Count() - 1];
        stem.Replace(".p3d", "");
        if (stem != alt)
        {
            vehicle = PasTryStudioTransport(stem, pos, flags);
            if (vehicle)
                return vehicle;
        }

        PasEnsureModelClassIndex();
        string matched;
        if (m_PasModelClasses.Find(modelKey, matched) && matched != alt && matched != stem)
            return PasTryStudioTransport(matched, pos, flags);
        return null;
    }

    Object PasFallback(string model, vector pos, int flags)
    {
        Object obj = PasTryType(m_PasAlt[m_PasIndex], pos, flags);
        if (obj)
            return obj;
        string key = PasModelKey(model);
        TStringArray parts = new TStringArray;
        key.Split("/", parts);
        if (parts.Count() == 0)
            return null;
        string stem = parts[parts.Count() - 1];
        stem.Replace(".p3d", "");
        obj = PasTryType(stem, pos, flags);
        if (obj)
            return obj;
        PasEnsureModelClassIndex();
        string matched;
        if (m_PasModelClasses.Find(key, matched) && matched != stem && matched != m_PasAlt[m_PasIndex])
            return PasTryType(matched, pos, flags);
        return null;
    }

	void PasKeepTransportPose()
	{
		if (!m_PasHoldTransport || !m_PasObject)
			return;
		if (dBodyIsSet(m_PasObject) && dBodyIsDynamic(m_PasObject))
		{
			dBodyEnableGravity(m_PasObject, false);
			dBodyDynamic(m_PasObject, false);
		}

		// Some vehicle simulations can update the entity independently of its
		// rigid body. Restore the staged transform only if it has shifted.
		vector actual[4];
		m_PasObject.GetTransform(actual);
		for (int axis = 0; axis < 4; axis++)
		{
			if (vector.Distance(actual[axis], m_PasTransportPose[axis]) > 0.001)
			{
				m_PasObject.SetTransform(m_PasTransportPose);
				return;
			}
		}
	}

	void PasShowObject(string spawn)
	{
		float groundY = m_PasBoxFloor;
		vector pos = PasSlotCentre(m_PasBoxCentre[1]);
		vector ori = Vector(0, 0, 0);
		m_PasHoldTransport = false;
		m_PasObject = PasSpawnModel(spawn, pos);
		if (!m_PasObject)
			return;

		// Stand the object on the floor, then frame it.
		vector mm[2];
		float radius = m_PasObject.ClippingInfo(mm);
		if (vector.Distance(mm[0], mm[1]) < 0.01)
			m_PasObject.GetCollisionBox(mm);
		// float the object with the middle of its box at the centre of the capture box
		vector boxMid = (mm[0] + mm[1]) * 0.5;
		float big = Math.Max(Math.Max(mm[1][0] - mm[0][0], mm[1][1] - mm[0][1]), mm[1][2] - mm[0][2]);
		vector mid = PasSlotCentre(m_PasBoxFloor + Math.Max(15, big * 1.2));
		m_PasMin = mm[0];
		m_PasMax = mm[1];
		m_PasMid = mid;
		m_PasFrameObj = m_PasObject;
		m_PasFrameMin = mm[0];
		m_PasFrameMax = mm[1];
		m_PasShift = Vector(0, 0, 0);
		m_PasBackdrop = false;
		m_PasFlat = false;
		m_PasGround = false;
		if (m_PasDecal)
		{
			string lowSpawn = spawn;
			lowSpawn.ToLower();
			m_PasGround = PasDecalAxis() == 1 && !lowSpawn.Contains("nolc");
			PasFaceCamera(1);
			m_PasBackdrop = PasWantsWall(spawn) && !m_PasGround;
			if (m_PasBackdrop)
			{
				PasDecalExtent();
				PasPlaceWall(m_PasDecalW, m_PasDecalH);
				if (!m_PasWall)
					m_PasBackdrop = false;
			}
		}
		else
		{
			m_PasObject.SetPosition(mid - boxMid);
			// Include model-only vehicle paths as well as native vehicle classes.
			string modelKey = PasModelKey(spawn);
			m_PasHoldTransport = m_PasObject.IsInherited(Transport) || modelKey.IndexOf("dz/vehicles/") == 0;
			if (m_PasHoldTransport)
			{
				m_PasObject.GetTransform(m_PasTransportPose);
				// Use the intended position even if the native body has not accepted it yet.
				m_PasTransportPose[3] = mid - boxMid;
				PasKeepTransportPose();
			}
			m_PasTarget = m_PasObject.ModelToWorld((mm[0] + mm[1]) * 0.5);
		}
		m_PasCreature = !m_PasDecal && m_PasObject.IsInherited(DayZCreature);
		m_PasFrozen = false;
		if (m_PasCreature)
		{
			// animals and zombies stand on the studio's ground (in mid-air they fell out of shot);
			// framed on their collision box when it's sensible (the drawing box is metres too big)
			float cgx = mid[0];
			float cgz = mid[2];
			groundY = GetGame().SurfaceY(cgx, cgz);
			m_PasObject.SetPosition(Vector(cgx, groundY, cgz));
			vector cb[2];
			m_PasObject.GetCollisionBox(cb);
			float cbSize = vector.Distance(cb[0], cb[1]);
			if (cbSize > 0.05 && cbSize < vector.Distance(mm[0], mm[1]))
			{
				m_PasFrameMin = cb[0];
				m_PasFrameMax = cb[1];
			}
			m_PasTarget = m_PasObject.ModelToWorld((m_PasFrameMin + m_PasFrameMax) * 0.5);
			PasLog("Creature " + spawn + ": on the ground, drawing box " + vector.Distance(mm[0], mm[1]).ToString() + " m, collision box " + cbSize.ToString() + " m");
		}
		m_PasGroundY = groundY;
		if (m_PasGround)
			m_PasGroundY = GetGame().SurfaceY(m_PasMid[0], m_PasMid[2]);   // the camera can come down to it
		if (m_PasDecal)
			PasFrame(PAS_DECAL_YAW);
		else
			PasFrame(PAS_YAW);
	}

	// ---- decal mode: the wall behind the decal ----

	int PasViews()
	{
		if (m_PasDecal && (m_PasBackdrop || m_PasGround))
			return 3;
		return PAS_VIEWS;
	}

	// what capture.py is looking at: "" normally, else wall / side1 / side2 / both
	string PasViewKind()
	{
		if (!m_PasDecal || !(m_PasBackdrop || m_PasGround))
			return "";
		if (m_PasView == 0)
			return "side1";
		if (m_PasView == 1)
			return "side2";
		if (m_PasGround)
			return "ground";
		return "wall";
	}

	bool PasWantsWall(string spawn)
	{
		if (!PAS_DECAL_WALL)
			return false;
		string low = spawn;
		low.ToLower();
		return !low.Contains("wall");   // wall decals already are a wall
	}

	void PasCamAxes()
	{
		float yaw = PAS_DECAL_YAW * Math.DEG2RAD;
		float pitch = PAS_PITCH * Math.DEG2RAD;
		vector toCam = Vector(Math.Sin(yaw) * Math.Cos(pitch), Math.Sin(pitch), Math.Cos(yaw) * Math.Cos(pitch));
		m_PasCamF = toCam * -1.0;
		float rl = Math.Sqrt(m_PasCamF[2] * m_PasCamF[2] + m_PasCamF[0] * m_PasCamF[0]);
		if (rl < 0.001)
			rl = 0.001;
		m_PasCamR = Vector(m_PasCamF[2] / rl, 0, -m_PasCamF[0] / rl);
		m_PasCamU = PasCross(m_PasCamF, m_PasCamR);
	}

	// The backdrop's directions: a wall facing the camera, or for ground decals a slab lying flat.
	void PasBackdropAxes()
	{
		PasCamAxes();
		m_PasBX = m_PasCamR;
		if (m_PasFlat)
		{
			float hl = Math.Sqrt(m_PasCamF[0] * m_PasCamF[0] + m_PasCamF[2] * m_PasCamF[2]);
			if (hl < 0.001)
				hl = 0.001;
			m_PasBY = Vector(m_PasCamF[0] / hl, 0, m_PasCamF[2] / hl);   // away from the camera, level
			m_PasBN = Vector(0, -1, 0);                                   // down into the slab
		}
		else
		{
			m_PasBY = m_PasCamU;
			m_PasBN = m_PasCamF;
		}
	}

	// The decal's width and height as the camera sees it, and how far its back is behind m_PasMid.
	void PasDecalExtent()
	{
		PasBackdropAxes();
		vector mm[2];
		mm[0] = m_PasMin;
		mm[1] = m_PasMax;
		float hw = 0.05;
		float hh = 0.05;
		float back = 0;
		vector centre = m_PasMid + m_PasShift;
		for (int ix = 0; ix < 2; ix++)
		{
			for (int iy = 0; iy < 2; iy++)
			{
				for (int iz = 0; iz < 2; iz++)
				{
					vector cw = m_PasObject.ModelToWorld(Vector(mm[ix][0], mm[iy][1], mm[iz][2])) - centre;
					hw = Math.Max(hw, Math.AbsFloat(vector.Dot(cw, m_PasBX)));
					hh = Math.Max(hh, Math.AbsFloat(vector.Dot(cw, m_PasBY)));
					back = Math.Max(back, vector.Dot(cw, m_PasBN));
				}
			}
		}
		m_PasDecalW = hw * 2;
		m_PasDecalH = hh * 2;
		m_PasDecalBack = back;
	}

	// A plain concrete wall, at least w x h metres (plus a margin), facing the camera just behind
	// the decal. Picks the wall shape that fits best and scales it.
	void PasPlaceWall(float w, float h)
	{
		if (m_PasWall)
			GetGame().ObjectDelete(m_PasWall);
		m_PasWall = null;
		float needW = w * PAS_WALL_MARGIN + 0.2;
		float needH = h * PAS_WALL_MARGIN + 0.2;
		// true sizes of two plain flat walls (width, height), from the catalogue
		// (wall_indcnc2_3 is a patterned panel on legs: not used)
		TStringArray models = {"DZ\\structures_bliss\\walls\\wall_indcnc4_4.p3d", "DZ\\structures_bliss\\walls\\wall_indcnc4_8.p3d"};
		TFloatArray widths = {4.06, 8.04};
		TFloatArray heights = {3.0, 3.0};
		int best = 0;
		float bestScale = 1;
		// the small wall, unless the decal needs it blown up past full size: then the long one
		int startAt = 0;
		if (PAS_WALL_LONG_ONLY)
			startAt = 1;
		for (int i = startAt; i < models.Count(); i++)
		{
			float sc = Math.Max(needW / widths[i], needH / heights[i]);
			sc = Math.Max(sc, PAS_WALL_MIN_SCALE);
			best = i;
			bestScale = sc;
			if (sc <= PAS_WALL_MAX_SCALE)
				break;
		}
		m_PasWall = GetGame().CreateStaticObjectUsingP3D(models[best], m_PasMid, Vector(0, 0, 0), 1.0, true);
		if (!m_PasWall)
		{
			PasLog("Decal mode: couldn't make the wall " + models[best]);
			return;
		}
		PasBackdropAxes();
		vector mat[4];
		mat[0] = m_PasBX;
		mat[1] = m_PasBY;
		mat[2] = m_PasBN;     // models are seen from their -Z side: that side faces the camera (or up, as a slab)
		mat[3] = m_PasMid;
		m_PasWall.SetTransform(mat);
		m_PasWall.SetScale(bestScale);
		vector wb[2];
		m_PasWall.GetCollisionBox(wb);
		if (vector.Distance(wb[0], wb[1]) < 0.01)
			m_PasWall.ClippingInfo(wb);
		vector wc = (wb[0] + wb[1]) * 0.5;
		vector cWorld = m_PasWall.ModelToWorld(wc);
		// how far the wall's front face is in front of its centre
		float front = 0;
		for (int jx = 0; jx < 2; jx++)
		{
			for (int jy = 0; jy < 2; jy++)
			{
				for (int jz = 0; jz < 2; jz++)
				{
					vector cv = m_PasWall.ModelToWorld(Vector(wb[jx][0], wb[jy][1], wb[jz][2])) - cWorld;
					front = Math.Min(front, vector.Dot(cv, m_PasBN));
				}
			}
		}
		vector want = m_PasMid + m_PasBN * (m_PasDecalBack + PAS_WALL_GAP - front);
		m_PasWall.SetPosition(m_PasWall.GetPosition() + want - cWorld);
		m_PasFrameObj = m_PasWall;
		m_PasFrameMin = wb[0];
		m_PasFrameMax = wb[1];
		m_PasTarget = m_PasMid;
		PasLog("Decal mode: wall " + models[best] + " x" + bestScale.ToString() + " for a " + w.ToString() + " x " + h.ToString() + " m decal (wall box " + wb[0].ToString() + " " + wb[1].ToString() + ")");
	}

	// Out of shot, for the picture of the wall on its own: just behind the wall, so nothing
	// about it changes (sending it far away made slower PCs unload its paint).
	void PasHideDecal()
	{
		if (!m_PasObject)
			return;
		if (m_PasGround)
			m_PasObject.SetPosition(m_PasObject.GetPosition() - Vector(0, 30, 0));   // under the ground
		else
			m_PasObject.SetPosition(m_PasObject.GetPosition() + m_PasBN * (m_PasDecalBack * 2 + 3.0));
	}

	// The next picture of a decal (view 0 was set up by PasShowObject).
	void PasDecalView(int view)
	{
		if (!m_PasBackdrop && !m_PasGround)
		{
			PasFaceCamera(-1);
			PasFrame(PAS_DECAL_YAW);
			return;
		}
		m_PasShift = Vector(0, 0, 0);
		if (view == 1)
			PasFaceCamera(-1);   // side 2
		else
			PasHideDecal();      // last: the wall on its own, to compare with
		PasFrame(PAS_DECAL_YAW);
	}

	// Make one object from a class name or a model path, unturned, at pos.
	Object PasSpawnModel(string spawn, vector pos)
	{
		Object obj = null;
		vector ori = Vector(0, 0, 0);
		int flags = ECE_SETUP | ECE_CREATEPHYSICS | ECE_NOLIFETIME | ECE_KEEPHEIGHT | ECE_NOSURFACEALIGN;
		string modelKey = PasModelKey(spawn);
		if (spawn.Contains("\\") || spawn.Contains("/") || (modelKey.Length() >= 4 && modelKey.Substring(modelKey.Length() - 4, 4) == ".p3d"))
		{
			if (!m_PasDecal && modelKey.IndexOf("dz/vehicles/") == 0 && !modelKey.Contains("/proxy/"))
				obj = PasSpawnVehicleModel(modelKey, pos, flags);
			if (!obj)
				obj = GetGame().CreateStaticObjectUsingP3D(spawn, pos, ori, 1.0, true);
			if (!obj)
				obj = PasFallback(spawn, pos, flags);
		}
		else
		{
			obj = GetGame().CreateObjectEx(spawn, pos, flags, RF_IGNORE);
		}
		if (!obj)
			return null;
		obj.SetOrientation(ori);
		if (obj.IsInherited(EntityAI))
		{
			EntityAI ent = EntityAI.Cast(obj);
			ent.SetAllowDamage(false);
		}
		// Use each real vehicle's own factory/debug preset. It knows its
		// compatible wheels, colour-matched bodywork and mechanical parts.
		if (!m_PasDecal)
		{
			Transport transport = Transport.Cast(obj);
			if (transport)
			{
				transport.OnDebugSpawn();
				PasLog("Studio vehicle " + transport.GetType() + ": " + transport.GetInventory().AttachmentCount().ToString() + " attachments fitted");
			}
			else if (modelKey.IndexOf("dz/vehicles/") == 0 && !modelKey.Contains("/proxy/"))
				PasLog("Studio vehicle model only (no matching class with attachments): " + spawn);
		}
		return obj;
	}

	// Where the current object goes: its own spot (see PAS_SPREAD), at the given height.
	vector PasSlotCentre(float height)
	{
		if (!PAS_SPREAD)
			return Vector(PAS_CENTRE, height, PAS_CENTRE);
		int slot = m_PasIndex % (PAS_SLOTS_ACROSS * PAS_LEVELS);
		int across = slot % PAS_SLOTS_ACROSS - PAS_SLOTS_ACROSS / 2;
		int level = slot / PAS_SLOTS_ACROSS;
		float k = across;
		float up = level;
		// sideways to the camera's line of sight, so the other spots are never in shot
		float yaw = PAS_YAW * Math.DEG2RAD;
		return Vector(PAS_CENTRE + Math.Cos(yaw) * k * PAS_SLOT_GAP, height + up * PAS_LEVEL_GAP, PAS_CENTRE - Math.Sin(yaw) * k * PAS_SLOT_GAP);
	}

	vector PasCross(vector a, vector b)
	{
		return Vector(a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]);
	}

	// Decal mode: turn the object so its flat face (the thinnest side of its box) points straight
	// at the camera; side -1 turns the other face to the camera. Its box centre stays on m_PasMid.
	// Which model axis is the current decal's face: from the catalogue (the game's box is padded
	// for flat decals), else the thinnest side of the box. 1 = lies on the ground.
	int PasDecalAxis()
	{
		int k = m_PasAxis[m_PasIndex];
		if (k >= 0 && k <= 2)
			return k;
		float s0 = m_PasMax[0] - m_PasMin[0];
		float s1 = m_PasMax[1] - m_PasMin[1];
		float s2 = m_PasMax[2] - m_PasMin[2];
		if (s0 <= s1 && s0 <= s2)
			return 0;
		if (s2 <= s0 && s2 <= s1)
			return 2;
		return 1;
	}

	void PasFaceCamera(int side)
	{
		if (!m_PasObject)
			return;
		int k = PasDecalAxis();
		m_PasFlat = m_PasGround;
		// the camera's own directions: f forward (camera to object), rr screen right, su screen up
		PasCamAxes();
		vector f = m_PasCamF;
		vector rr = m_PasCamR;
		vector su = m_PasCamU;
		vector toCam = f * -1.0;
		vector place = m_PasMid + m_PasShift;
		float sgn = side;
		// Lay the decal's own axes on the camera's (DayZ models are read from their -Z side with
		// +X to the right and +Y up): signs (face Z) read normally; wall decals (face X) the same
		// way round; ground decals (face Y) as if looking down from above, +Z up.
		// Side -1 shows the other face. Every case is a proper turn, never a mirror image.
		vector mat[4];
		if (k == 2)
		{
			mat[0] = rr * sgn;
			mat[1] = su;
			mat[2] = f * sgn;
		}
		else if (k == 0)
		{
			mat[0] = f * sgn;
			mat[1] = su;
			mat[2] = rr * (-sgn);
		}
		else if (m_PasGround)
		{
			// ground decal: lies flat on the terrain, face up (side -1: face down), +Z away from
			// the camera so road markings read the right way
			float hl = Math.Sqrt(f[0] * f[0] + f[2] * f[2]);
			if (hl < 0.001)
				hl = 0.001;
			mat[0] = rr * sgn;
			mat[1] = Vector(0, 1, 0) * sgn;
			mat[2] = Vector(f[0] / hl, 0, f[2] / hl);
		}
		else
		{
			// "nolc" ground decal: turned up to face the camera, on the wall
			mat[0] = rr * sgn;
			mat[1] = toCam * sgn;
			mat[2] = su;
		}
		vector bm = (m_PasMin + m_PasMax) * 0.5;
		if (k == 1 && m_PasGround)
		{
			// its own origin on the ground (decal models sit at their origin; the box is padded)
			float gx = m_PasMid[0];
			float gz = m_PasMid[2];
			mat[3] = Vector(gx, GetGame().SurfaceY(gx, gz), gz);
			m_PasObject.SetTransform(mat);
			float groundDot = PasFaceDot(bm, Vector(0, 1, 0), mat[1]);
			PasLog("Decal mode: " + m_PasSpawns[m_PasIndex] + " side " + side.ToString() + ", on the ground, turn " + groundDot.ToString());
			vector gc = m_PasObject.ModelToWorld(bm);
			m_PasTarget = Vector(gc[0], mat[3][1], gc[2]);
			return;
		}
		mat[3] = place - (mat[0] * bm[0] + mat[1] * bm[1] + mat[2] * bm[2]);
		m_PasObject.SetTransform(mat);
		vector axis = Vector(0, 1, 0);
		vector want = mat[1];
		if (k == 0)
		{
			axis = Vector(1, 0, 0);
			want = mat[0];
		}
		if (k == 2)
		{
			axis = Vector(0, 0, 1);
			want = mat[2];
		}
		float faceDot = PasFaceDot(bm, axis, want);
		PasLog("Decal mode: " + m_PasSpawns[m_PasIndex] + " side " + side.ToString() + ", face axis " + k.ToString() + ", turn " + faceDot.ToString());
		if (faceDot < 0.9)
		{
			// the game didn't take the turn: photograph it the normal way, lying flat
			PasLog("Decal mode: couldn't turn " + m_PasSpawns[m_PasIndex] + " to face the camera; photographing it flat.");
			m_PasObject.SetOrientation(Vector(0, 0, 0));
		}
		// put its box centre back on m_PasMid, whichever way it ended up
		vector c = m_PasObject.ModelToWorld(bm);
		m_PasObject.SetPosition(m_PasObject.GetPosition() + place - c);
		m_PasTarget = m_PasMid;
	}

	// How well the object's local axis (from its box centre) points along dir, in the world: 1 = exactly.
	float PasFaceDot(vector bm, vector axis, vector dir)
	{
		vector a = m_PasObject.ModelToWorld(bm);
		vector b = m_PasObject.ModelToWorld(bm + axis);
		vector d = b - a;
		float dlen = d.Length();
		if (dlen < 0.0001)
			return 0;
		return (d[0] * dir[0] + d[1] * dir[1] + d[2] * dir[2]) / dlen;
	}

	// Put the camera so the whole box fits, looking from yawDeg around the object.
	void PasFrame(float yawDeg)
	{
		vector mm[2];
		mm[0] = m_PasFrameMin;
		mm[1] = m_PasFrameMax;
		if (!m_PasFrameObj)
			m_PasFrameObj = m_PasObject;
		vector target = m_PasTarget;
		float groundY = m_PasGroundY;
		float sx = mm[1][0] - mm[0][0];
		float sy = mm[1][1] - mm[0][1];
		float sz = mm[1][2] - mm[0][2];

		float pitchDeg = PAS_PITCH;
		if (sy < 0.2 * Math.Max(sx, sz) && !m_PasDecal)
			pitchDeg = PAS_FLAT_PITCH;
		if (m_PasDecal && m_PasFlat)
			pitchDeg = PAS_GROUND_PITCH;
		float yaw = yawDeg * Math.DEG2RAD;
		float pitch = pitchDeg * Math.DEG2RAD;
		vector offset = Vector(Math.Sin(yaw) * Math.Cos(pitch), Math.Sin(pitch), Math.Cos(yaw) * Math.Cos(pitch));

		// Camera axes: f looks from the camera to the object, r to the right, u up.
		vector f = Vector(-offset[0], -offset[1], -offset[2]);
		float rl = Math.Sqrt(f[2] * f[2] + f[0] * f[0]);
		if (rl < 0.001)
			rl = 0.001;
		vector rr = Vector(f[2] / rl, 0, -f[0] / rl);
		vector uu = Vector(rr[1] * f[2] - rr[2] * f[1], rr[2] * f[0] - rr[0] * f[2], rr[0] * f[1] - rr[1] * f[0]);

		// Distance at which all 8 corners of the box fit in a square view.
		float tanHalf = Math.Tan(PAS_FOV * 0.5);
		float dist = 0.3;
		float front = 0;      // how far the box reaches towards the camera
		for (int ix = 0; ix < 2; ix++)
		{
			for (int iy = 0; iy < 2; iy++)
			{
				for (int iz = 0; iz < 2; iz++)
				{
					vector w = m_PasFrameObj.ModelToWorld(Vector(mm[ix][0], mm[iy][1], mm[iz][2])) - target;
					float px = Math.AbsFloat(w[0] * rr[0] + w[1] * rr[1] + w[2] * rr[2]);
					float py = Math.AbsFloat(w[0] * uu[0] + w[1] * uu[1] + w[2] * uu[2]);
					float pz = w[0] * f[0] + w[1] * f[1] + w[2] * f[2];
					float need = Math.Max(px, py) / tanHalf - pz;
					if (need > dist)
						dist = need;
					if (-pz > front)
						front = -pz;
				}
			}
		}
		dist = dist * PAS_MARGIN;

		// Zoomed in on a small object: move the camera closer (the game loads sharper textures
		// for things near the camera) and narrow the view only for what's left. The zoom comes
		// from the object's real outline on screen; the game's box around animals is several
		// times their size, so keeping outside that box left the camera metres away.
		m_PasLastYaw = yawDeg;
		m_PasFovZoom = 1;
		if (m_PasZoom > 1)
		{
			float closeDist = Math.Max(dist / m_PasZoom, PAS_MIN_CAM_DIST);
			if (closeDist > dist)
				closeDist = dist;
			m_PasFovZoom = m_PasZoom * closeDist / dist;
			dist = closeDist;
		}

		vector camPos = target + offset * dist;
		if (camPos[1] < groundY + 0.3)
			camPos[1] = groundY + 0.3;

		m_PasCamera.SetPosition(camPos);
		m_PasCamera.LookAt(target);
		m_PasCamera.SetFOV(PasZoomFov());
		m_PasLastDistance = dist;
	}

	// The camera's field of view, narrowed by the zoom the capture tool asked for.
	float PasZoomFov()
	{
		if (m_PasZoom <= 1 || m_PasFovZoom <= 1)
			return PAS_FOV;
		return 2.0 * Math.Atan(Math.Tan(PAS_FOV * 0.5) / m_PasFovZoom);
	}

	void PasSignalReady()
	{
		string status = "ok";
		if (!m_PasObject)
		{
			status = "failed";
			string missing = PasModelKey(m_PasSpawns[m_PasIndex]);
			if (missing.Length() >= 4 && missing.Substring(missing.Length() - 4, 4) == ".p3d")
				status = "failed_after_class";
			PasLog("Could not spawn " + m_PasSpawns[m_PasIndex]);
		}
		FileHandle fh = OpenFile("$profile:pa_studio_ready.txt", FileMode.WRITE);
		if (fh != 0)
		{
			FPrintln(fh, m_PasSeq.ToString() + "|" + m_PasIds[m_PasIndex] + "|" + m_PasSpawns[m_PasIndex] + "|" + status + "|" + m_PasLastDistance.ToString() + "|" + m_PasView.ToString() + "|" + PasViewKind());
			CloseFile(fh);
		}
	}

	bool PasPictureTaken()
	{
		string path = "$profile:pa_studio_done.txt";
		if (!FileExist(path))
			return false;
		FileHandle fh = OpenFile(path, FileMode.READ);
		if (fh == 0)
			return false;
		string line;
		FGets(fh, line);
		CloseFile(fh);
		line.TrimInPlace();
		// "<number>" or "<number>|zoom|<factor>": the object came out small, so the capture
		// tool wants the camera zoomed in and the picture taken again
		TStringArray parts = new TStringArray;
		line.Split("|", parts);
		if (parts.Count() == 0 || parts[0].ToInt() != m_PasSeq)
			return false;
		m_PasZoomAsk = 0;
		if (parts.Count() > 2 && parts[1] == "zoom")
			m_PasZoomAsk = parts[2].ToFloat();
		DeleteFile(path);
		return true;
	}

	// Note which object is on show, so a crash can be traced to it next start.
	void PasMarkCurrent(string spawn)
	{
		FileHandle fh = OpenFile("$profile:pa_studio_current.txt", FileMode.WRITE);
		if (fh != 0)
		{
			FPrintln(fh, spawn);
			CloseFile(fh);
		}
	}

	void PasRemoveObject()
	{
		if (m_PasObject)
			GetGame().ObjectDelete(m_PasObject);
		m_PasObject = null;
		if (m_PasTwin)
			GetGame().ObjectDelete(m_PasTwin);
		m_PasTwin = null;
		if (m_PasWall)
			GetGame().ObjectDelete(m_PasWall);
		m_PasWall = null;
		m_PasFrameObj = null;
	}

	void PasFinish()
	{
		DeleteFile("$profile:pa_studio_current.txt");
		m_PasState = 4;
		DeleteFile("$profile:pa_studio_ready.txt");
		FileHandle fh = OpenFile("$profile:pa_studio_ready.txt", FileMode.WRITE);
		if (fh != 0)
		{
			FPrintln(fh, "finished");
			CloseFile(fh);
		}
		PasLog("Finished: " + m_PasIds.Count().ToString() + " objects.");
	}

	void PasLog(string text)
	{
		Print("[PatchAtlasStudio] " + text);
		FileHandle fh = OpenFile("$profile:pa_studio_log.txt", FileMode.APPEND);
		if (fh != 0)
		{
			FPrintln(fh, text);
			CloseFile(fh);
		}
	}
};

Mission CreateCustomMission(string path)
{
	return new CustomMission();
}

void main()
{
	// The player waits well off to the side of the camera's view and can't be hurt.
	// (The camera looks along the X = Z diagonal, so the +X/-Z direction is out of frame.)
	float px = PAS_CENTRE + 1200;
	float pz = PAS_CENTRE - 1200;
	float py = GetGame().SurfaceY(px, pz);
	PlayerBase player = PlayerBase.Cast(GetGame().CreatePlayer(NULL, "SurvivorM_Mirek", Vector(px, py, pz), 0, "NONE"));
	if (player)
	{
		player.SetAllowDamage(false);
		GetGame().SelectPlayer(NULL, player);
	}
}

// Patch Atlas class fallback v1
