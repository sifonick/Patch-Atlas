// Patch Atlas Map Capture - offline mission that photographs a map from straight above.
//
// map_capture.py copies this file into <captures>\mission\PAMapCapture.<world>\init.c and starts
// DayZ offline on it (DayZ_x64.exe -mission=...). The world comes from the folder name.
// The mission hides the HUD, fixes the time (midday) and weather (clear, no fog), and moves a
// static camera that looks straight down. map_capture.py takes the screenshots.
//
// Files in the profile folder ($profile: = %LOCALAPPDATA%\DayZ):
//   pa_mapcap_cmd.txt    in:  one command, deleted once read:
//                               shot|seq|x|y|z|fovRadians|settleSeconds|eyeAccom|viewDistance   (eyeAccom < 0 = automatic)
//                               quit
//   pa_mapcap_ready.txt  out: seq|x|y|z|fov|eyeAccomInUse|groundY   (the camera is there: take the picture)
//   pa_mapcap_alive.txt  out: rewritten every 2 seconds while the mission runs ("alive|<seconds>")
//   pa_mapcap_log.txt    out: what the mission did

const int   PMC_HOUR = 12;          // time of day (midday: short shadows)
const int   PMC_MINUTE = 0;
const float PMC_TERRAIN_VIEW = 6000.0;
const float PMC_VIEW_DISTANCE = 2000.0;   // until a shot says how far it needs (kept small: memory)

class CustomMission: MissionGameplay
{
	protected Camera m_PmcCamera;
	protected bool m_PmcStarted;
	protected float m_PmcStartDelay;
	protected float m_PmcAlive;
	protected float m_PmcKeep;
	protected int m_PmcState;        // 0 waiting for a command, 1 settling, 2 waiting for the picture
	protected float m_PmcTimer;
	protected float m_PmcSettle;
	protected string m_PmcReady;
	protected float m_PmcEyeAccom = -1;
	protected float m_PmcRunTime;
	protected float m_PmcView = PMC_VIEW_DISTANCE;

	override void OnUpdate(float timeslice)
	{
		super.OnUpdate(timeslice);
		m_PmcRunTime += timeslice;
		m_PmcAlive += timeslice;
		if (m_PmcAlive > 2.0)
		{
			m_PmcAlive = 0;
			PmcWrite("$profile:pa_mapcap_alive.txt", "alive|" + m_PmcRunTime.ToString());
		}
		if (!m_PmcStarted)
		{
			// Taking over the camera in the very first frames crashes DayZ: wait a few seconds.
			m_PmcStartDelay += timeslice;
			if (m_PmcStartDelay < 4.0)
				return;
			m_PmcStarted = true;
			PmcSetup();
			return;
		}
		// Nothing on screen but the world: HUD, crosshair, chat and notifications off every frame.
		if (m_HudRootWidget)
			m_HudRootWidget.Show(false);
		PmcHideHud();
		m_PmcKeep += timeslice;
		if (m_PmcKeep > 10.0)
		{
			m_PmcKeep = 0;
			PmcKeepLook();
			PmcKeepPlayerAlive();
		}
		PmcHoldTime();
		if (m_PmcEyeAccom >= 0)
			GetGame().GetWorld().SetEyeAccom(m_PmcEyeAccom);
		PmcTick(timeslice);
	}

	void PmcSetup()
	{
		DeleteFile("$profile:pa_mapcap_ready.txt");
		PmcLog("Map capture mission started on " + GetGame().GetWorldName() + ", world size " + GetGame().GetWorld().GetWorldSize().ToString());
		PmcKeepLook();
		PmcKeepPlayerAlive();
		PmcHideHud();
		vector p = Vector(100, GetGame().SurfaceY(100, 100) + 1000, 100);
		m_PmcCamera = Camera.Cast(GetGame().CreateObject("staticcamera", p, true));
		if (!m_PmcCamera)
		{
			PmcLog("Could not create the camera.");
			return;
		}
		m_PmcCamera.SetActive(true);
		m_PmcCamera.SetNearPlane(1.0);
		m_PmcCamera.SetFocus(0, 0);
		m_PmcCamera.SetOrientation(Vector(0, -90, 0));
		PmcLog("Camera ready.");
	}

	// The game keeps pulling its clock back to the PC's time, so midday is checked every frame.
	void PmcHoldTime()
	{
		int yy, mo, dd, hh, mi;
		World world = GetGame().GetWorld();
		world.GetDate(yy, mo, dd, hh, mi);
		if (hh != PMC_HOUR || mi != PMC_MINUTE || mo != 6)
			world.SetDate(2026, 6, 15, PMC_HOUR, PMC_MINUTE);
	}

	void PmcKeepLook()
	{
		World world = GetGame().GetWorld();
		world.SetTimeMultiplier(0);
		world.SetDate(2026, 6, 15, PMC_HOUR, PMC_MINUTE);
		// Terrain to the horizon (a short view distance brings the distance haze into the picture);
		// objects - millions of trees - only as far as the shot needs, or the game runs out of memory.
		world.SetViewDistance(PMC_TERRAIN_VIEW);
		world.SetObjectViewDistance(m_PmcView);
		Weather weather = GetGame().GetWeather();
		weather.MissionWeather(true);
		weather.GetOvercast().Set(0, 0, 0);
		weather.GetRain().Set(0, 0, 0);
		weather.GetFog().Set(0, 0, 0);
		weather.GetSnowfall().Set(0, 0, 0);
		weather.SetDynVolFogDistanceDensity(0, 0);
		weather.SetDynVolFogHeightDensity(0, 0);
		weather.SetWindMaximumSpeed(0);
		weather.SetStorm(0, 1, 1);
	}

	void PmcHideHud()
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

	void PmcKeepPlayerAlive()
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

	void PmcTick(float dt)
	{
		if (!m_PmcCamera)
			return;
		if (m_PmcState == 0)
		{
			PmcReadCommand();
			return;
		}
		if (m_PmcState == 1)
		{
			m_PmcTimer += dt;
			if (m_PmcTimer < m_PmcSettle)
				return;
			float acc = GetGame().GetWorld().GetEyeAccom();
			PmcWrite("$profile:pa_mapcap_ready.txt", m_PmcReady + "|" + acc.ToString());
			m_PmcState = 2;
			return;
		}
		if (m_PmcState == 2)
		{
			// map_capture.py deletes ready.txt once the picture is saved
			if (!FileExist("$profile:pa_mapcap_ready.txt"))
				m_PmcState = 0;
		}
	}

	void PmcReadCommand()
	{
		string path = "$profile:pa_mapcap_cmd.txt";
		if (!FileExist(path))
			return;
		FileHandle fh = OpenFile(path, FileMode.READ);
		if (fh == 0)
			return;
		string line;
		FGets(fh, line);
		CloseFile(fh);
		line = line.Trim();
		if (line == "")
			return;  // still being written
		DeleteFile(path);
		TStringArray parts = new TStringArray;
		line.Split("|", parts);
		if (parts[0] == "quit")
		{
			PmcLog("Quit asked.");
			GetGame().RequestExit(0);
			return;
		}
		if (parts[0] != "shot" || parts.Count() < 8)
		{
			PmcLog("Unknown command: " + line);
			return;
		}
		string seq = parts[1];
		float x = parts[2].ToFloat();
		float y = parts[3].ToFloat();
		float z = parts[4].ToFloat();
		float fov = parts[5].ToFloat();
		m_PmcSettle = parts[6].ToFloat();
		m_PmcEyeAccom = parts[7].ToFloat();
		if (parts.Count() >= 9 && parts[8].ToFloat() > 100)
			m_PmcView = parts[8].ToFloat();
		// The game syncs its own clock after loading, so midday is set again before every shot.
		PmcKeepLook();
		// Exposure: left to the game unless a fixed value is given. (SetEyeAccom(-1) does not mean
		// automatic: it closes the exposure down and the world goes black.)

		m_PmcCamera.SetPosition(Vector(x, y, z));
		m_PmcCamera.SetOrientation(Vector(0, -90, 0));
		m_PmcCamera.SetFOV(fov);
		vector cp = m_PmcCamera.GetPosition();
		float ground = GetGame().SurfaceY(cp[0], cp[2]);
		m_PmcReady = seq + "|" + cp[0].ToString() + "|" + cp[1].ToString() + "|" + cp[2].ToString() + "|" + fov.ToString() + "|" + ground.ToString();
		m_PmcTimer = 0;
		m_PmcState = 1;
	}

	void PmcWrite(string path, string text)
	{
		FileHandle fh = OpenFile(path, FileMode.WRITE);
		if (fh != 0)
		{
			FPrintln(fh, text);
			CloseFile(fh);
		}
	}

	void PmcLog(string text)
	{
		Print("[PatchAtlasMapCapture] " + text);
		FileHandle fh = OpenFile("$profile:pa_mapcap_log.txt", FileMode.APPEND);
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
	// A character is needed for an offline game; it can't be hurt and is moved under each shot.
	float px = 100;
	float pz = 100;
	PlayerBase player = PlayerBase.Cast(GetGame().CreatePlayer(NULL, "SurvivorM_Mirek", Vector(px, GetGame().SurfaceY(px, pz), pz), 0, "NONE"));
	if (player)
	{
		player.SetAllowDamage(false);
		GetGame().SelectPlayer(NULL, player);
	}
}
