[... earlier output omitted: 848 lines, 32860 characters dropped from the start ...]
                            break;
                        }
                        case World::ElementType::track: flags |= 1; break;
                        case World::ElementType::road: flags |= 2; break;
                        case World::ElementType::station: flags |= 4; break;
                        case World::ElementType::building: flags |= 8; break;
                        case World::ElementType::industry: flags |= 16; break;
                        case World::ElementType::tree: flags |= 32; break;
                        case World::ElementType::wall: flags |= 64; break;
                        default: break;
                    }
                }
                j.arr().num(baseZ).num(slope).num(water).num(flags).endArr();
            }
            j.endArr();
        }
        j.endArr();
    }

    // ---------------------------------------------------------------- game commands
    static World::Pos3 getPos3(const YAML::Node& a)
    {
        // Accept world coords x,y,z or tile coords tx,ty plus z (world units) / baseZ (small z).
        int32_t x, y, z;
        if (a["tx"])
        {
            x = static_cast<int32_t>(geti(a, "tx") * World::kTileSize);
            y = static_cast<int32_t>(geti(a, "ty") * World::kTileSize);
        }
        else
        {
            x = static_cast<int32_t>(geti(a, "x"));
            y = static_cast<int32_t>(geti(a, "y"));
        }
        if (a["baseZ"])
        {
            z = static_cast<int32_t>(geti(a, "baseZ") * World::kSmallZStep);
        }
        else
        {
            z = static_cast<int32_t>(geti(a, "z", 0));
        }
        return World::Pos3(x, y, z);
    }

    static World::Pos2 getPos2(const YAML::Node& a, const char* px, const char* py)
    {
        return World::Pos2(static_cast<int32_t>(geti(a, px)), static_cast<int32_t>(geti(a, py)));
    }

    static GameCommands::registers buildRegs(const std::string& cmd, const YAML::Node& a, GameCommands::GameCommand& outCmd)
    {
        using namespace GameCommands;
#define BR_RET(ARGS)                  \
    outCmd = decltype(ARGS)::command; \
    return registers(ARGS)

        if (cmd == "createTrack")
        {
            TrackPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.mods = geti(a, "mods", 0);
            r.unkFlags = geti(a, "unkFlags", 0);
            r.bridge = geti(a, "bridge", 0xFF);
            r.trackObjectId = geti(a, "trackObjectId");
            r.unk = getb(a, "unk", false);
            BR_RET(r);
        }
        if (cmd == "removeTrack")
        {
            TrackRemovalArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.index = geti(a, "index", 0);
            r.trackObjectId = geti(a, "trackObjectId");
            BR_RET(r);
        }
        if (cmd == "createTrainStation")
        {
            TrainStationPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.index = geti(a, "index", 0);
            r.trackObjectId = geti(a, "trackObjectId");
            r.type = geti(a, "type");
            BR_RET(r);
        }
        if (cmd == "removeTrainStation")
        {
            TrainStationRemovalArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.index = geti(a, "index", 0);
            r.type = geti(a, "type");
            BR_RET(r);
        }
        if (cmd == "createSignal")
        {
            SignalPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.index = geti(a, "index", 0);
            r.type = geti(a, "type");
            r.trackObjType = geti(a, "trackObjectId");
            r.sides = geti(a, "sides", 0xC000);
            BR_RET(r);
        }
        if (cmd == "removeSignal")
        {
            SignalRemovalArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.trackId = geti(a, "trackId");
            r.index = geti(a, "index", 0);
            r.trackObjType = geti(a, "trackObjectId");
            r.flags = geti(a, "sides", 0xC000);
            BR_RET(r);
        }
        if (cmd == "createRoad")
        {
            RoadPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.roadId = geti(a, "roadId");
            r.mods = geti(a, "mods", 0);
            r.bridge = geti(a, "bridge", 0xFF);
            r.roadObjectId = geti(a, "roadObjectId");
            r.unkFlags = geti(a, "unkFlags", 0);
            BR_RET(r);
        }
        if (cmd == "removeRoad")
        {
            RoadRemovalArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.roadId = geti(a, "roadId");
            r.sequenceIndex = geti(a, "index", 0);
            r.objectId = geti(a, "roadObjectId");
            BR_RET(r);
        }
        if (cmd == "createRoadStation")
        {
            RoadStationPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.roadId = geti(a, "roadId");
            r.index = geti(a, "index", 0);
            r.roadObjectId = geti(a, "roadObjectId");
            r.type = geti(a, "type");
            BR_RET(r);
        }
        if (cmd == "removeRoadStation")
        {
            RoadStationRemovalArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.roadId = geti(a, "roadId");
            r.index = geti(a, "index", 0);
            r.roadObjectId = geti(a, "roadObjectId");
            BR_RET(r);
        }
        if (cmd == "createAirport")
        {
            AirportPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.type = geti(a, "type");
            BR_RET(r);
        }
        if (cmd == "removeAirport")
        {
            AirportRemovalArgs r{};
            r.pos = getPos3(a);
            BR_RET(r);
        }
        if (cmd == "createPort")
        {
            PortPlacementArgs r{};
            r.pos = getPos3(a);
            r.rotation = geti(a, "rotation");
            r.type = geti(a, "type");
            BR_RET(r);
        }
        if (cmd == "vehicleCreate")
        {
            VehicleCreateArgs r{};
            r.vehicleId = static_cast<EntityId>(geti(a, "attachTo", 0xFFFF));
            r.vehicleType = geti(a, "vehicleObjectId");
            BR_RET(r);
        }
        if (cmd == "vehicleSell")
        {
            VehicleSellArgs r{};
            r.car = static_cast<EntityId>(geti(a, "vehicle"));
            BR_RET(r);
        }
        if (cmd == "vehicleClone")
        {
            VehicleCloneArgs r{};
            r.vehicleHeadId = static_cast<EntityId>(geti(a, "vehicle"));
            BR_RET(r);
        }
        if (cmd == "vehiclePlace")
        {
            VehiclePlacementArgs r{};
            r.pos = getPos3(a);
            r.trackAndDirection = geti(a, "trackAndDirection");
            r.trackProgress = geti(a, "trackProgress", 0);
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            r.convertGhost = false;
            BR_RET(r);
        }
        if (cmd == "vehiclePlaceAir")
        {
            VehicleAirPlacementArgs r{};
            r.stationId = static_cast<StationId>(geti(a, "station"));
            r.airportNode = geti(a, "airportNode");
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            r.convertGhost = false;
            BR_RET(r);
        }
        if (cmd == "vehiclePickup")
        {
            VehiclePickupArgs r{};
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            BR_RET(r);
        }
        if (cmd == "vehicleOrderInsert")
        {
            VehicleOrderInsertArgs r{};
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            r.orderOffset = geti(a, "orderOffset", 0);
            if (a["rawOrder"])
            {
                r.rawOrder = a["rawOrder"].as<uint64_t>();
            }
            else
            {
                const auto kind = gets(a, "order");
                if (kind == "stopAt")
                {
                    r.rawOrder = Vehicles::OrderStopAt(static_cast<StationId>(geti(a, "station"))).getRaw();
                }
                else if (kind == "routeThrough")
                {
                    r.rawOrder = Vehicles::OrderRouteThrough(static_cast<StationId>(geti(a, "station"))).getRaw();
                }
                else if (kind == "unloadAll")
                {
                    r.rawOrder = Vehicles::OrderUnloadAll(static_cast<uint8_t>(geti(a, "cargo"))).getRaw();
                }
                else if (kind == "waitFor")
                {
                    r.rawOrder = Vehicles::OrderWaitFor(static_cast<uint8_t>(geti(a, "cargo"))).getRaw();
                }
                else
                {
                    throw BridgeError("unknown order kind: " + kind);
                }
            }
            BR_RET(r);
        }
        if (cmd == "vehicleOrderDelete")
        {
            VehicleOrderDeleteArgs r{};
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            r.orderOffset = geti(a, "orderOffset");
            BR_RET(r);
        }
        if (cmd == "vehicleChangeRunningMode")
        {
            VehicleChangeRunningModeArgs r{};
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            const auto m = gets(a, "mode");
            using M = VehicleChangeRunningModeArgs::Mode;
            r.mode = m == "start" ? M::startVehicle : m == "stop" ? M::stopVehicle
                : m == "toggleLocalExpress"                       ? M::toggleLocalExpress
                                                                  : M::driveManually;
            BR_RET(r);
        }
        if (cmd == "vehicleRefit")
        {
            VehicleRefitArgs r{};
            r.head = static_cast<EntityId>(geti(a, "vehicle"));
            r.cargoType = geti(a, "cargo");
            BR_RET(r);
        }
        if (cmd == "changeLoan")
        {
            ChangeLoanArgs r{};
            r.newLoan = geti(a, "loan");
            BR_RET(r);
        }
        if (cmd == "raiseLand" || cmd == "lowerLand")
        {
            auto centre = getPos2(a, "x", "y");
            auto pa = a["x0"] ? getPos2(a, "x0", "y0") : centre;
            auto pb = a["x1"] ? getPos2(a, "x1", "y1") : centre;
            const auto corner = static_cast<World::MapSelectionType>(geti(a, "corner", 4)); // 4 = full tile
            if (cmd == "raiseLand")
            {
                RaiseLandArgs r{};
                r.centre = centre;
                r.pointA = pa;
                r.pointB = pb;
                r.corner = corner;
                BR_RET(r);
            }
            LowerLandArgs r{};
            r.centre = centre;
            r.pointA = pa;
            r.pointB = pb;
            r.corner = corner;
            BR_RET(r);
        }
        if (cmd == "clearLand")
        {
            ClearLandArgs r{};
            r.centre = getPos2(a, "x", "y");
            r.pointA = a["x0"] ? getPos2(a, "x0", "y0") : r.centre;
            r.pointB = a["x1"] ? getPos2(a, "x1", "y1") : r.centre;
            BR_RET(r);
        }
#undef BR_RET
        throw BridgeError("unknown command: " + cmd);
    }

    static void finishCommand(Json& j, uint32_t res, int64_t cashBefore)
    {
        using namespace GameCommands;
        const bool ok = res != kFailure;
        j.kv("ok", ok);
        if (ok)
        {
            j.kv("cost", static_cast<int32_t>(res));
        }
        else
        {
            j.kv("error", fmtString(getErrorText()));
        }
        auto* c = CompanyManager::get(CompanyManager::getControllingId());
        if (c != nullptr)
        {
            j.kv("cash", c->cash.asInt64());
            j.kv("cashDelta", c->cash.asInt64() - cashBefore);
        }
        auto& lr = getLegacyReturnState();
        j.key("last").obj();
        j.kv("station", enumValue(lr.lastPlacedTrackRoadStationId));
        j.kv("adjoiningStation", enumValue(lr.lastConstructedAdjoiningStation));
        j.kv("airport", enumValue(lr.lastPlacedAirport));
        j.kv("dock", enumValue(lr.lastPlacedDock));
        j.kv("vehicle", enumValue(lr.lastCreatedVehicleId));
        j.endObj();
    }

    static void doGameCommand(Json& j, const YAML::Node& req)
    {
        using namespace GameCommands;
        if (!SceneManager::isPlayMode() && !SceneManager::isEditorMode())
        {
            throw BridgeError("not in a game");
        }
        if (gets(req, "cmd") == "clearCrashedVehicle")
        {
            // Remove one crashed train of the controlling (player) company, following the game's own AI crash cleanup
            // (VehicleHead daily update): release routing/signal/crossing occupancy (sub_4AD778), mark it stopped, then
            // sell it (VehicleSell -> VehicleManager::deleteTrain lifts it off the track and frees cars, routing, orders,
            // messages and entities). Only a crashed head owned by the controlling company is accepted.
            const YAML::Node a = req["args"] ? req["args"] : req;
            const auto id = static_cast<EntityId>(geti(a, "vehicle", geti(a, "headId", 0xFFFF)));
            j.kv("cmd", "clearCrashedVehicle");
            Vehicles::VehicleHead* head = nullptr;
            for (auto* h : VehicleManager::VehicleList())
            {
                if (h->id == id)
                {
                    head = h;
                    break;
                }
            }
            auto fail = [&](const char* msg) { j.kv("ok", false).kv("error", msg); };
            if (head == nullptr)
            {
                fail("not a vehicle head");
                return;
            }
            if (head->owner != CompanyManager::getControllingId() || !CompanyManager::isPlayerCompany(head->owner))
            {
                fail("vehicle is not owned by the player company");
                return;
            }
            if (head->status != Vehicles::Status::crashed)
            {
                fail("vehicle is not crashed");
                return;
            }
            if (getb(req, "dry", false))
            {
                j.kv("ok", true);
                return;
            }
            auto* company = CompanyManager::get(head->owner);
            const int64_t before = company != nullptr ? company->cash.asInt64() : 0;
            head->sub_4AD778();
            head->status = Vehicles::Status::stopped;
            {
                Vehicles::Vehicle train(*head);
            }
            const auto stash = GameCommands::getUpdatingCompanyId();
            GameCommands::setUpdatingCompanyId(head->owner);
            GameCommands::VehicleSellArgs sell{};
            sell.car = id;
            GameCommands::setErrorText(StringIds::null);
            const auto res = GameCommands::doCommand(sell, GameCommands::Flags::apply | GameCommands::Flags::noErrorWindow);
            GameCommands::setUpdatingCompanyId(stash);
            finishCommand(j, res, before);
            bool stillThere = false;
            for (auto* h : VehicleManager::VehicleList())
            {
                if (h->id == id)
                {
                    stillThere = true;
                }
            }
            j.kv("removed", !stillThere);
            return;
        }
        const auto cmd = gets(req, "cmd");
        const YAML::Node args = req["args"] ? req["args"] : req;
        GameCommand gc{};
        registers regs = buildRegs(cmd, args, gc);
        Flags flags = getb(req, "dry", false) ? Flags::none : Flags::apply;
        flags |= Flags::noErrorWindow;
        if (req["extraFlags"])
        {
            flags |= static_cast<Flags>(geti(req, "extraFlags"));
        }
        regs.bl = enumValue(flags);

        auto& lr = getLegacyReturnState();
        lr.lastPlacedTrackRoadStationId = StationId::null;
        lr.lastConstructedAdjoiningStation = StationId::null;
        lr.lastPlacedAirport = StationId::null;
        lr.lastPlacedDock = StationId::null;
        lr.lastCreatedVehicleId = EntityId::null;
        setErrorText(StringIds::null);

        resetCommandNestLevel();
        setUpdatingCompanyId(CompanyManager::getControllingId());
        auto* c = CompanyManager::get(CompanyManager::getControllingId());
        const int64_t before = c ? c->cash.asInt64() : 0;
        const auto res = doCommand(gc, regs);
        j.kv("cmd", cmd);
        finishCommand(j, res, before);
    }

    static void doRawCommand(Json& j, const YAML::Node& req)
    {
        using namespace GameCommands;
        if (!SceneManager::isPlayMode() && !SceneManager::isEditorMode())
        {
            throw BridgeError("not in a game");
        }
        registers regs;
        regs.eax = static_cast<int32_t>(geti(req, "eax", kDefaultRegValue));
        regs.ebx = static_cast<int32_t>(geti(req, "ebx", 0));
        regs.ecx = static_cast<int32_t>(geti(req, "ecx", kDefaultRegValue));
        regs.edx = static_cast<int32_t>(geti(req, "edx", kDefaultRegValue));
        regs.esi = static_cast<int32_t>(geti(req, "esi", kDefaultRegValue));
        regs.edi = static_cast<int32_t>(geti(req, "edi", kDefaultRegValue));
        regs.ebp = static_cast<int32_t>(geti(req, "ebp", kDefaultRegValue));
        Flags flags = getb(req, "dry", false) ? Flags::none : Flags::apply;
        flags |= Flags::noErrorWindow;
        regs.bl = enumValue(flags);
        const auto gc = static_cast<GameCommand>(geti(req, "id"));
        resetCommandNestLevel();
        setUpdatingCompanyId(CompanyManager::getControllingId());
        auto* c = CompanyManager::get(CompanyManager::getControllingId());
        const int64_t before = c ? c->cash.asInt64() : 0;
        setErrorText(StringIds::null);
        const auto res = doCommand(gc, regs);
        finishCommand(j, res, before);
    }

    static void renameCompany(Json& j, const std::string& name)
    {
        using namespace GameCommands;
        const auto id = CompanyManager::getControllingId();
        ChangeCompanyNameArgs args{};
        args.companyId = id;
        std::memset(args.buffer, 0, sizeof(args.buffer));
        std::strncpy(args.buffer, name.c_str(), sizeof(args.buffer) - 1);
        uint32_t res = 0;
        resetCommandNestLevel();
        setUpdatingCompanyId(id);
        // The original sends the 36 byte name in three chunks; the last chunk applies it.
        for (uint16_t i : { uint16_t(1), uint16_t(2), uint16_t(0) })
        {
            args.bufferIndex = i;
            res = doCommand(args, Flags::apply | Flags::noErrorWindow);
        }
        j.kv("ok", res != kFailure);
        if (res == kFailure)
        {
            j.kv("error", fmtString(getErrorText()));
        }
        auto* c = CompanyManager::get(id);
        j.kv("name", c ? fmtString(c->name) : "");
    }

    // ---------------------------------------------------------------- editor / new game helpers
    static void editorOptions(Json& j, const YAML::Node& req)
    {
        auto& o = Scenario::getOptions();
        auto& gs = getGameState();
        if (req["startYear"])
        {
            o.scenarioStartYear = geti(req, "startYear");
        }
        if (req["numberOfTowns"])
        {
            o.numberOfTowns = geti(req, "numberOfTowns");
        }
        if (req["maxTownSize"])
        {
            o.maxTownSize = geti(req, "maxTownSize");
        }
        if (req["numberOfIndustries"])
        {
            o.numberOfIndustries = geti(req, "numberOfIndustries");
        }
        if (req["seaLevel"])
        {
            gs.seaLevel = geti(req, "seaLevel");
        }
        if (req["hillDensity"])
        {
            o.hillDensity = geti(req, "hillDensity");
        }
        if (req["topographyStyle"])
        {
            o.topographyStyle = static_cast<Scenario::TopographyStyle>(geti(req, "topographyStyle"));
        }
        if (req["maxCompetingCompanies"])
        {
            gs.maxCompetingCompanies = geti(req, "maxCompetingCompanies");
            o.maxCompetingCompanies = gs.maxCompetingCompanies;
        }
        if (req["competitorStartDelay"])
        {
            gs.competitorStartDelay = geti(req, "competitorStartDelay");
        }
        if (req["scenarioName"])
        {
            const auto n = gets(req, "scenarioName");
            std::memset(o.scenarioName, 0, sizeof(o.scenarioName));
            std::strncpy(o.scenarioName, n.c_str(), sizeof(o.scenarioName) - 1);
        }
        j.kv("startYear", o.scenarioStartYear).kv("numberOfTowns", o.numberOfTowns).kv("maxTownSize", o.maxTownSize);
        j.kv("numberOfIndustries", o.numberOfIndustries).kv("seaLevel", gs.seaLevel).kv("hillDensity", o.hillDensity);
        j.kv("topographyStyle", static_cast<int>(o.topographyStyle)).kv("maxCompetingCompanies", gs.maxCompetingCompanies);
        j.kv("competitorStartDelay", gs.competitorStartDelay).kv("scenarioName", std::string(o.scenarioName));
        j.kv("generator", static_cast<int>(o.generator));
        auto* climate = ObjectManager::get<ClimateObject>();
        j.kv("climate", climate ? fmtString(climate->name) : "");
    }

    // Mirrors EditorController::goToNextStep() for Step::scenarioOptions, but with a given path and no file dialog.
    static void editorSaveScenario(Json& j, const std::string& pathStr)
    {
        if (!SceneManager::isEditorMode())
        {
            throw BridgeError("not in the scenario editor");
        }
        if (!Game::hasFlags(GameStateFlags::tileManagerLoaded))
        {
            throw BridgeError("no landscape generated yet");
        }
        auto& options = Scenario::getOptions();
        auto& gameState = getGameState();
        options.scenarioText.flags = 0xFF | options.scenarioText.flags;
        if (strnlen(options.scenarioName, sizeof(options.scenarioName)) == 0)
        {
            StringManager::formatString(options.scenarioName, StringIds::unnamed);
        }
        options.scenarioFlags |= Scenario::ScenarioFlags::landscapeGenerationDone;
        Scenario::drawScenarioMiniMapImage();
        options.maxCompetingCompanies = CompanyManager::getMaxCompetingCompanies();
        options.competitorStartDelay = CompanyManager::getCompetitorStartDelay();
        gameState.numberOfIndustries = options.numberOfIndustries;
        options.objective = Scenario::getObjective();
        options.objectiveDeliveredCargo = ObjectManager::getHeader(LoadedObjectHandle{ ObjectType::cargo, options.objective.deliveredCargoType });
        options.currency = ObjectManager::getHeader(LoadedObjectHandle{ ObjectType::currency, 0 });
        options.editorStep = EditorController::Step::null;
        gameState.multiplayerPrng = gameState.rng;
        auto path = std::filesystem::u8path(pathStr);
        path.replace_extension(S5::extensionSC5);
        const bool ok = S5::exportGameStateToFile(path, S5::SaveFlags::scenario | S5::SaveFlags::noWindowClose);
        options.editorStep = EditorController::Step::scenarioOptions;
        j.kv("ok", ok).kv("path", path.u8string());
    }

    // ---------------------------------------------------------------- dispatch
    static std::string handle(const std::string& line);

    static std::string handle(const std::string& line)
    {
        Json j;
        j.obj();
        YAML::Node req;
        try
        {
            req = YAML::Load(line);
            if (!req.IsMap())
            {
                throw BridgeError("request must be a JSON object");
            }
            if (req["seq"])
            {
                j.kv("seq", geti(req, "seq"));
            }
            const auto op = gets(req, "op");
            j.kv("op", op);
            if (op == "ping")
            {
                j.kv("ok", true).kv("pong", true);
            }
            else if (op == "info")
            {
                j.kv("ok", true);
                writeInfo(j);
            }
            else if (op == "companies")
            {
                j.kv("ok", true).key("companies");
                writeCompanies(j);
            }
            else if (op == "towns")
            {
                j.kv("ok", true).key("towns");
                writeTowns(j);
            }
            else if (op == "industries")
            {
                j.kv("ok", true).key("industries");
                writeIndustries(j);
            }
            else if (op == "stations")
            {
                j.kv("ok", true).key("stations");
                writeStations(j, static_cast<int>(geti(req, "owner", -1)));
            }
            else if (op == "vehicles")
            {
                j.kv("ok", true).key("vehicles");
                writeVehicles(j, static_cast<int>(geti(req, "owner", -1)));
            }
            else if (op == "objects")
            {
                j.kv("ok", true).key("objects");
                writeObjects(j, gets(req, "type"));
            }
            else if (op == "tile")
            {
                j.kv("ok", true).key("elements");
                writeTile(j, static_cast<int>(geti(req, "tx")), static_cast<int>(geti(req, "ty")));
            }
            else if (op == "area")
            {
                j.kv("ok", true);
                writeArea(j, geti(req, "x0"), geti(req, "y0"), geti(req, "x1"), geti(req, "y1"));
            }
            else if (op == "do")
            {
                doGameCommand(j, req);
            }
            else if (op == "raw")
            {
                doRawCommand(j, req);
            }
            else if (op == "renameCompany")
            {
                renameCompany(j, gets(req, "name"));
            }
            else if (op == "setSpeed")
            {
                GameCommands::SetGameSpeedArgs a{ static_cast<GameSpeed>(geti(req, "speed")) };
                GameCommands::doCommand(a, GameCommands::Flags::apply);
                j.kv("ok", true).kv("gameSpeed", static_cast<int>(SceneManager::getGameSpeed()));
            }
            else if (op == "pause")
            {
                const bool p = getb(req, "paused", true);
                if (p)
                {
                    SceneManager::setPauseFlag(PauseFlags::player);
                }
                else
                {
                    SceneManager::unsetPauseFlag(PauseFlags::player);
                }
                j.kv("ok", true).kv("paused", SceneManager::isPaused());
            }
            else if (op == "save")
            {
                if (!SceneManager::isPlayMode())
                {
                    throw BridgeError("not in a game");
                }
                auto path = std::filesystem::u8path(gets(req, "path"));
                path.replace_extension(S5::extensionSV5);
                const bool ok = S5::exportGameStateToFile(path, S5::SaveFlags::noWindowClose);
                j.kv("ok", ok).kv("path", path.u8string());
            }
            else if (op == "load")
            {
                auto path = std::filesystem::u8path(gets(req, "path"));
                if (!std::filesystem::is_regular_file(path))
                {
                    throw BridgeError("no such file");
                }
                Game::setActiveSavePath(path.u8string());
                SceneManager::requestSceneLoad(SceneManager::SceneId::gameplay, path, S5::LoadFlags::none);
                j.kv("ok", true).kv("requested", true);
            }
            else if (op == "startScenario")
            {
                auto path = std::filesystem::u8path(gets(req, "path"));
                if (!std::filesystem::is_regular_file(path))
                {
                    throw BridgeError("no such file");
                }
                // Starting a scenario normally happens from the title screen; leave editor mode first.
                SceneManager::removeSceneFlags(SceneManager::Flags::editor);
                const bool ok = Scenario::loadAndStart(path);
                j.kv("ok", ok);
            }
            else if (op == "editorInit")
            {
                EditorController::init();
                j.kv("ok", true).kv("requested", true);
            }
            else if (op == "editorOptions")
            {
                j.kv("ok", true);
                editorOptions(j, req);
            }
            else if (op == "editorNext")
            {
                if (!SceneManager::isEditorMode())
                {
                    throw BridgeError("not in the scenario editor");
                }
                EditorController::goToNextStep();
                j.kv("ok", true).kv("editorStep", static_cast<int>(Scenario::getOptions().editorStep));
            }
            else if (op == "editorGenerate")
            {
                if (!SceneManager::isEditorMode())
                {
                    throw BridgeError("not in the scenario editor");
                }
                Scenario::generateLandscape();
                j.kv("ok", true).kv("towns", TownManager::towns().size()).kv("industries", IndustryManager::industries().size());
            }
            else if (op == "editorSaveScenario")
            {
                editorSaveScenario(j, gets(req, "path"));
            }
            else if (op == "availableObjects")
            {
                j.kv("ok", true).key("objects");
                writeAvailableObjects(j, gets(req, "type"));
            }
            else if (op == "editorSelectObject")
            {
                editorSelectObject(j, gets(req, "type"), gets(req, "dat"), getb(req, "select", true));
            }
            else if (op == "returnToTitle")
            {
                Game::returnToTitle();
                j.kv("ok", true).kv("requested", true);
            }
            else if (op == "batch")
            {
                // Run several requests in one frame: {"op":"batch","reqs":[{...},{...}]} -> {"results":[...]}
                if (!req["reqs"] || !req["reqs"].IsSequence())
                {
                    throw BridgeError("batch needs reqs: [...]");
                }
                j.kv("ok", true).key("results").arr();
                for (const auto& sub : req["reqs"])
                {
                    YAML::Emitter em;
                    em << YAML::Flow << YAML::DoubleQuoted << sub;
                    j.rawValue(handle(std::string(em.c_str())));
                }
                j.endArr();
            }
            else if (op == "view")
            {
                auto* w = Ui::WindowManager::getMainWindow();
                if (w == nullptr)
                {
                    throw BridgeError("no main window");
                }
                const auto x = static_cast<int32_t>(geti(req, "tx") * World::kTileSize + 16);
                const auto y = static_cast<int32_t>(geti(req, "ty") * World::kTileSize + 16);
                const auto z = static_cast<int32_t>(geti(req, "z", 0));
                w->viewportCentreOnTile(World::Pos3(x, y, z));
                j.kv("ok", true);
            }
            else if (op == "closeWindows")
            {
                Ui::WindowManager::closeAllFloatingWindows();
                j.kv("ok", true);
            }
            else
            {
                throw BridgeError("unknown op: " + op);
            }
        }
        catch (const std::exception& e)
        {
            Json err;
            err.obj();
            if (req.IsMap() && req["seq"])
            {
                try
                {
                    err.kv("seq", req["seq"].as<int64_t>());
                }
                catch (...)
                {
                }
            }
            err.kv("ok", false).kv("error", std::string("bridge: ") + e.what()).endObj();
            return err.s();
        }
        j.endObj();
        return j.s();
    }

    // ---------------------------------------------------------------- socket plumbing
    struct Pending
    {
        std::string line;
        std::promise<std::string> reply;
    };

    static std::mutex _mutex;
    static std::deque<std::shared_ptr<Pending>> _queue;
    static std::once_flag _startOnce;
    static std::atomic<bool> _enabled{ false };

    static bool writeAll(int fd, const std::string& s)
    {
        size_t off = 0;
        while (off < s.size())
        {
            auto n = ::send(fd, s.data() + off, s.size() - off, MSG_NOSIGNAL);
            if (n <= 0)
            {
                return false;
            }
            off += static_cast<size_t>(n);
        }
        return true;
    }

    static void clientThread(int fd)
    {
        std::string buf;
        char chunk[4096];
        while (true)
        {
            auto n = ::recv(fd, chunk, sizeof(chunk), 0);
            if (n <= 0)
            {
                break;
            }
            buf.append(chunk, static_cast<size_t>(n));
            size_t nl;
            while ((nl = buf.find('\n')) != std::string::npos)
            {
                auto line = buf.substr(0, nl);
                buf.erase(0, nl + 1);
                if (line.empty())
                {
                    continue;
                }
                auto p = std::make_shared<Pending>();
                p->line = std::move(line);
                auto fut = p->reply.get_future();
                {
                    std::lock_guard lk(_mutex);
                    _queue.push_back(p);
                }
                auto reply = fut.get();
                reply += '\n';
                if (!writeAll(fd, reply))
                {
                    ::close(fd);
                    return;
                }
            }
        }
        ::close(fd);
    }

    static void serverThread(std::string path)
    {
        int s = ::socket(AF_UNIX, SOCK_STREAM, 0);
        if (s < 0)
        {
            Logging::error("ScriptBridge: socket() failed");
            return;
        }
        sockaddr_un addr{};
        addr.sun_family = AF_UNIX;
        if (path.size() >= sizeof(addr.sun_path))
        {
            Logging::error("ScriptBridge: socket path too long");
            return;
        }
        std::strncpy(addr.sun_path, path.c_str(), sizeof(addr.sun_path) - 1);
        ::unlink(path.c_str());
        auto oldMask = ::umask(0077);
        if (::bind(s, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0)
        {
            ::umask(oldMask);
            Logging::error("ScriptBridge: bind() failed for {}", path);
            return;
        }
        ::umask(oldMask);
        ::chmod(path.c_str(), 0600);
        ::listen(s, 4);
        Logging::info("ScriptBridge: listening on {}", path);
        while (true)
        {
            int c = ::accept(s, nullptr, nullptr);
            if (c < 0)
            {
                continue;
            }
            std::thread(clientThread, c).detach();
        }
    }

    void poll()
    {
        std::call_once(_startOnce, [] {
            const char* p = std::getenv("OPENLOCO_BRIDGE_SOCKET");
            if (p != nullptr && *p != '\0')
            {
                _enabled = true;
                std::thread(serverThread, std::string(p)).detach();
            }
        });
        if (!_enabled)
        {
            return;
        }

        // Handle at most a few requests per frame so the game keeps running.
        for (int i = 0; i < 64; i++)
        {
            std::shared_ptr<Pending> p;
            {
                std::lock_guard lk(_mutex);
                if (_queue.empty())
                {
                    return;
                }
                p = _queue.front();
                _queue.pop_front();
            }
            std::string reply;
            try
            {
                reply = handle(p->line);
            }
            catch (...)
            {
                reply = R"({"ok":false,"error":"bridge: internal error"})";
            }
            p->reply.set_value(std::move(reply));
        }
    }
}

#endif
