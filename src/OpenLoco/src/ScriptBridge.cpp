// ScriptBridge: local-only automation channel for OpenLoco.
// Enabled only when OPENLOCO_BRIDGE_SOCKET is set: a Unix domain socket (mode 0600) that accepts
// JSON lines {"op": "...", ...} and answers one JSON line per request. Requests run on the game
// thread between frames, so every game command goes through the normal GameCommands path for the
// controlling (player) company.
#include "ScriptBridge.h"

#if defined(_WIN32)

namespace OpenLoco::ScriptBridge
{
    void poll()
    {
    }
}

#else

#include "Date.h"
#include "Economy/Economy.h"
#include "EditorController.h"
#include "Entities/EntityManager.h"
#include "Game.h"
#include "GameCommands/Airports/CreateAirport.h"
#include "GameCommands/Airports/RemoveAirport.h"
#include "GameCommands/Company/ChangeLoan.h"
#include "GameCommands/Company/RenameCompanyName.h"
#include "GameCommands/Docks/CreatePort.h"
#include "GameCommands/GameCommands.h"
#include "GameCommands/General/SetGameSpeed.h"
#include "GameCommands/Road/CreateRoad.h"
#include "GameCommands/Road/CreateRoadStation.h"
#include "GameCommands/Road/RemoveRoad.h"
#include "GameCommands/Road/RemoveRoadStation.h"
#include "GameCommands/Terraform/ClearLand.h"
#include "GameCommands/Terraform/LowerLand.h"
#include "GameCommands/Terraform/RaiseLand.h"
#include "GameCommands/Track/CreateSignal.h"
#include "GameCommands/Track/CreateTrack.h"
#include "GameCommands/Track/CreateTrainStation.h"
#include "GameCommands/Track/RemoveSignal.h"
#include "GameCommands/Track/RemoveTrack.h"
#include "GameCommands/Track/RemoveTrainStation.h"
#include "GameCommands/Vehicles/CloneVehicle.h"
#include "GameCommands/Vehicles/CreateVehicle.h"
#include "GameCommands/Vehicles/VehicleChangeRunningMode.h"
#include "GameCommands/Vehicles/VehicleOrderDelete.h"
#include "GameCommands/Vehicles/VehicleOrderInsert.h"
#include "GameCommands/Vehicles/VehiclePickup.h"
#include "GameCommands/Vehicles/VehiclePlace.h"
#include "GameCommands/Vehicles/VehiclePlaceAir.h"
#include "GameCommands/Vehicles/VehicleRefit.h"
#include "GameCommands/Vehicles/VehicleSell.h"
#include "GameState.h"
#include "GameStateFlags.h"
#include "Localisation/Formatting.h"
#include "Localisation/StringIds.h"
#include "Localisation/StringManager.h"
#include "Logging.h"
#include "Map/RoadElement.h"
#include "Map/StationElement.h"
#include "Map/SurfaceElement.h"
#include "Map/TileManager.h"
#include "Map/TrackElement.h"
#include "Objects/AirportObject.h"
#include "Objects/BridgeObject.h"
#include "Objects/CargoObject.h"
#include "Objects/ClimateObject.h"
#include "Objects/DockObject.h"
#include "Objects/ObjectIndex.h"
#include "Objects/ObjectManager.h"
#include "Objects/RoadObject.h"
#include "Objects/RoadStationObject.h"
#include "Objects/TrackExtraObject.h"
#include "Objects/TrackObject.h"
#include "Objects/TrainSignalObject.h"
#include "Objects/TrainStationObject.h"
#include "Objects/VehicleObject.h"
#include "S5/S5.h"
#include "Scenario/Scenario.h"
#include "Scenario/ScenarioManager.h"
#include "Scenario/ScenarioOptions.h"
#include "SceneManager.h"
#include "Ui/Window.h"
#include "Ui/WindowManager.h"
#include "Vehicles/OrderManager.h"
#include "Vehicles/Orders.h"
#include "Vehicles/Vehicle.h"
#include "Vehicles/Vehicle1.h"
#include "Vehicles/Vehicle2.h"
#include "Vehicles/VehicleBody.h"
#include "Vehicles/VehicleHead.h"
#include "Vehicles/VehicleManager.h"
#include "World/CompanyManager.h"
#include "World/IndustryManager.h"
#include "World/StationManager.h"
#include "World/TownManager.h"

#include <yaml-cpp/yaml.h>

#include <atomic>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <future>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>

#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace OpenLoco::ScriptBridge
{
    using namespace OpenLoco::Diagnostics;

    // ---------------------------------------------------------------- tiny JSON writer
    class Json
    {
        std::string _s;
        std::vector<bool> _first;
        bool _pendingKey = false;

        void sep()
        {
            if (_pendingKey)
            {
                _pendingKey = false;
                return;
            }
            if (!_first.empty())
            {
                if (!_first.back())
                {
                    _s += ',';
                }
                _first.back() = false;
            }
        }

    public:
        static std::string esc(std::string_view v)
        {
            std::string o;
            o.reserve(v.size() + 2);
            o += '"';
            for (unsigned char c : v)
            {
                switch (c)
                {
                    case '"': o += "\\\""; break;
                    case '\\': o += "\\\\"; break;
                    case '\n': o += "\\n"; break;
                    case '\r': o += "\\r"; break;
                    case '\t': o += "\\t"; break;
                    default:
                        if (c < 0x20)
                        {
                            char b[8];
                            snprintf(b, sizeof(b), "\\u%04x", c);
                            o += b;
                        }
                        else if (c >= 0x80)
                        {
                            // Locomotion strings are a Latin-1-like codepage; keep ASCII only.
                            o += '?';
                        }
                        else
                        {
                            o += static_cast<char>(c);
                        }
                }
            }
            o += '"';
            return o;
        }
        Json& obj()
        {
            sep();
            _s += '{';
            _first.push_back(true);
            return *this;
        }
        Json& endObj()
        {
            _s += '}';
            _first.pop_back();
            return *this;
        }
        Json& arr()
        {
            sep();
            _s += '[';
            _first.push_back(true);
            return *this;
        }
        Json& endArr()
        {
            _s += ']';
            _first.pop_back();
            return *this;
        }
        Json& key(std::string_view k)
        {
            sep();
            _s += esc(k);
            _s += ':';
            _pendingKey = true;
            return *this;
        }
        Json& str(std::string_view v)
        {
            sep();
            _s += esc(v);
            return *this;
        }
        Json& num(int64_t v)
        {
            sep();
            _s += std::to_string(v);
            return *this;
        }
        Json& boolean(bool v)
        {
            sep();
            _s += v ? "true" : "false";
            return *this;
        }
        Json& null()
        {
            sep();
            _s += "null";
            return *this;
        }
        Json& rawValue(const std::string& v)
        {
            sep();
            _s += v;
            return *this;
        }
        template<typename T>
        Json& kv(std::string_view k, T v)
        {
            key(k);
            if constexpr (std::is_same_v<T, bool>)
            {
                return boolean(v);
            }
            else if constexpr (std::is_convertible_v<T, std::string_view>)
            {
                return str(v);
            }
            else
            {
                return num(static_cast<int64_t>(v));
            }
        }
        const std::string& s() const { return _s; }
    };

    struct BridgeError : std::runtime_error
    {
        using std::runtime_error::runtime_error;
    };

    // ---------------------------------------------------------------- request helpers
    static int64_t geti(const YAML::Node& n, const char* k)
    {
        if (!n[k])
        {
            throw BridgeError(std::string("missing field: ") + k);
        }
        return n[k].as<int64_t>();
    }
    static int64_t geti(const YAML::Node& n, const char* k, int64_t def)
    {
        if (!n[k] || n[k].IsNull())
        {
            return def;
        }
        return n[k].as<int64_t>();
    }
    static bool getb(const YAML::Node& n, const char* k, bool def)
    {
        if (!n[k] || n[k].IsNull())
        {
            return def;
        }
        return n[k].as<bool>();
    }
    static std::string gets(const YAML::Node& n, const char* k)
    {
        if (!n[k])
        {
            throw BridgeError(std::string("missing field: ") + k);
        }
        return n[k].as<std::string>();
    }

    static std::string trimmed(std::string v)
    {
        while (!v.empty() && (v.back() == ' ' || v.back() == '\0'))
        {
            v.pop_back();
        }
        return v;
    }

    static std::string fmtString(StringId id)
    {
        if (id == StringIds::null)
        {
            return {};
        }
        char buf[512]{};
        StringManager::formatString(buf, sizeof(buf), id);
        return buf;
    }

    template<typename T>
    static std::string fmtNameWithArg(StringId id, T arg)
    {
        char buf[512]{};
        FormatArguments args{};
        args.push(arg);
        StringManager::formatString(buf, sizeof(buf), id, args);
        return buf;
    }

    static const char* sceneName()
    {
        if (SceneManager::isTitleMode())
        {
            return "title";
        }
        if (SceneManager::isEditorMode())
        {
            return "editor";
        }
        if (SceneManager::isPlayMode())
        {
            return "play";
        }
        return "other";
    }

    // ---------------------------------------------------------------- state readers
    static void writeInfo(Json& j)
    {
        j.kv("scene", sceneName());
        j.kv("paused", SceneManager::isPaused());
        j.kv("gameSpeed", static_cast<int>(SceneManager::getGameSpeed()));
        auto d = getCurrentDate();
        j.key("date").obj().kv("year", d.year).kv("month", static_cast<int>(d.month)).kv("day", d.day).endObj();
        j.kv("dayCount", getCurrentDay());
        j.kv("ticks", ScenarioManager::getScenarioTicks());
        j.kv("controllingCompany", enumValue(CompanyManager::getControllingId()));
        j.kv("editorStep", static_cast<int>(Scenario::getOptions().editorStep));
        j.kv("tileManagerLoaded", Game::hasFlags(GameStateFlags::tileManagerLoaded));
        j.kv("mapSize", World::kMapColumns);
        j.kv("savePath", Game::getActiveSavePath());
    }

    static void writeCompanies(Json& j)
    {
        j.arr();
        for (auto& c : CompanyManager::companies())
        {
            j.obj();
            j.kv("id", enumValue(c.id()));
            j.kv("name", fmtString(c.name));
            j.kv("owner", fmtString(c.ownerName));
            j.kv("cash", c.cash.asInt64());
            j.kv("loan", c.currentLoan);
            j.kv("maxLoan", Economy::getInflationAdjustedCost(CompanyManager::getMaxLoanSize(), 0, 8));
            j.kv("performanceIndex", c.performanceIndex);
            j.kv("isPlayer", c.id() == CompanyManager::getControllingId());
            j.kv("hqX", c.headquartersX);
            j.kv("hqY", c.headquartersY);
            j.endObj();
        }
        j.endArr();
    }

    static void writeTowns(Json& j)
    {
        j.arr();
        for (auto& t : TownManager::towns())
        {
            j.obj();
            j.kv("id", enumValue(t.id()));
            j.kv("name", fmtString(t.name));
            j.kv("x", t.x).kv("y", t.y);
            j.kv("tileX", t.x / World::kTileSize).kv("tileY", t.y / World::kTileSize);
            j.kv("population", t.population);
            j.kv("size", static_cast<int>(t.size));
            j.kv("numBuildings", t.numBuildings);
            j.kv("numStations", t.numStations);
            j.kv("numberOfAirports", t.numberOfAirports);
            j.endObj();
        }
        j.endArr();
    }

    static void writeIndustries(Json& j)
    {
        j.arr();
        for (auto& ind : IndustryManager::industries())
        {
            j.obj();
            j.kv("id", enumValue(ind.id()));
            j.kv("name", fmtString(ind.name));
            j.kv("x", ind.x).kv("y", ind.y);
            j.kv("tileX", ind.x / World::kTileSize).kv("tileY", ind.y / World::kTileSize);
            j.kv("objectId", ind.objectId);
            j.kv("town", enumValue(ind.town));
            j.key("producedPrevMonth").arr().num(ind.producedCargoQuantityPreviousMonth[0]).num(ind.producedCargoQuantityPreviousMonth[1]).endArr();
            j.endObj();
        }
        j.endArr();
    }

    static void writeStations(Json& j, int ownerFilter)
    {
        j.arr();
        for (auto& st : StationManager::stations())
        {
            if (ownerFilter >= 0 && enumValue(st.owner) != ownerFilter)
            {
                continue;
            }
            j.obj();
            j.kv("id", enumValue(st.id()));
            j.kv("name", fmtNameWithArg(st.name, static_cast<uint16_t>(enumValue(st.town))));
            j.kv("owner", enumValue(st.owner));
            j.kv("x", st.x).kv("y", st.y).kv("z", st.z);
            j.kv("tileX", st.x / World::kTileSize).kv("tileY", st.y / World::kTileSize);
            j.kv("town", enumValue(st.town));
            j.kv("flags", static_cast<int>(st.flags));
            j.kv("numTiles", st.stationTileSize);
            j.key("cargo").arr();
            for (size_t i = 0; i < kMaxCargoStats; i++)
            {
                auto& cs = st.cargoStats[i];
                if (cs.quantity == 0 && cs.rating == 0 && cs.isAccepted() == false)
                {
                    continue;
                }
                j.obj().kv("cargo", i).kv("quantity", cs.quantity).kv("rating", cs.rating).kv("accepted", cs.isAccepted()).endObj();
            }
            j.endArr();
            j.key("tiles").arr();
            for (int i = 0; i < st.stationTileSize; i++)
            {
                auto& p = st.stationTiles[i];
                j.arr().num(p.x).num(p.y).num(p.z).endArr();
            }
            j.endArr();
            j.endObj();
        }
        j.endArr();
    }

    static void writeVehicles(Json& j, int ownerFilter)
    {
        j.arr();
        for (auto* head : VehicleManager::VehicleList())
        {
            if (ownerFilter >= 0 && enumValue(head->owner) != ownerFilter)
            {
                continue;
            }
            j.obj();
            j.kv("id", enumValue(head->id));
            j.kv("owner", enumValue(head->owner));
            j.kv("ordinal", head->ordinalNumber);
            j.kv("vehicleType", static_cast<int>(head->vehicleType));
            j.kv("mode", static_cast<int>(head->mode));
            j.kv("status", static_cast<int>(head->status));
            j.kv("placed", head->isPlaced());
            j.kv("trackX", head->tileX).kv("trackY", head->tileY).kv("trackBaseZ", head->tileBaseZ); // world coords of the current track/road piece
            j.kv("x", head->position.x).kv("y", head->position.y).kv("z", head->position.z);
            j.kv("trackType", head->trackType);
            j.kv("stationId", enumValue(head->stationId));
            j.kv("currentOrder", head->currentOrder);
            j.kv("sizeOfOrderTable", head->sizeOfOrderTable);
            j.kv("breakdownFlags", static_cast<int>(head->breakdownFlags));
            j.kv("lastAverageSpeed", head->lastAverageSpeed.getRaw());
            j.key("cars").arr();
            Vehicles::Vehicle train(*head);
            for (auto& car : train.cars)
            {
                if (car.body != nullptr)
                {
                    j.num(car.body->objectId);
                }
            }
            j.endArr();
            j.key("carTiles").arr();
            for (auto& car : train.cars)
            {
                if (car.body != nullptr)
                {
                    j.arr().num(car.body->position.x / 32).num(car.body->position.y / 32).endArr();
                }
            }
            j.endArr();
            j.kv("profitThisMonth", train.veh2->profit[0]);
            j.kv("profitRecent4Months", train.veh2->totalRecentProfit());
            j.kv("reliability", train.veh2->reliability);
            j.kv("ageDays", static_cast<int64_t>(getCurrentDay()) - static_cast<int64_t>(train.veh1->dayCreated));
            j.kv("orderTableOffset", head->orderTableOffset);
            j.key("orders").arr();
            {
                Vehicles::OrderRingView ring(head->orderTableOffset);
                for (auto& order : ring)
                {
                    j.obj();
                    j.kv("type", static_cast<int>(order.getType()));
                    j.kv("offset", static_cast<int64_t>(order.getOffset()) - static_cast<int64_t>(head->orderTableOffset));
                    if (auto* os = order.as<Vehicles::OrderStopAt>())
                    {
                        j.kv("station", enumValue(os->getStation()));
                    }
                    else if (auto* orr = order.as<Vehicles::OrderRouteThrough>())
                    {
                        j.kv("station", enumValue(orr->getStation()));
                    }
                    j.endObj();
                }
            }
            j.endArr();
            j.endObj();
        }
        j.endArr();
    }

    static const char* kObjectTypeNames[] = {
        "interfaceSkin", "sound", "currency", "steam", "cliffEdge", "water", "land", "townNames", "cargo", "wall", "trackSignal", "levelCrossing", "streetLight", "tunnel", "bridge", "trainStation", "trackExtra", "track", "roadStation", "roadExtra", "road", "airport", "dock", "vehicle", "tree", "snow", "climate", "hillShapes", "building", "scaffolding", "industry", "region", "competitor", "scenarioText"
    };

    static int objectTypeFromName(const std::string& n)
    {
        for (int i = 0; i < static_cast<int>(std::size(kObjectTypeNames)); i++)
        {
            if (n == kObjectTypeNames[i])
            {
                return i;
            }
        }
        throw BridgeError("unknown object type: " + n);
    }

    static void writeObjects(Json& j, const std::string& typeName)
    {
        const auto type = static_cast<ObjectType>(objectTypeFromName(typeName));
        j.arr();
        for (LoadedObjectId i = 0; i < ObjectManager::getMaxObjects(type); i++)
        {
            auto* any = ObjectManager::getAny({ type, i });
            if (any == nullptr)
            {
                continue;
            }
            j.obj();
            j.kv("id", i);
            auto hdr = ObjectManager::getHeader({ type, i });
            j.kv("dat", trimmed(std::string(hdr.getName())));
            switch (type)
            {
                case ObjectType::vehicle:
                {
                    auto* o = ObjectManager::get<VehicleObject>(i);
                    j.kv("name", fmtString(o->name));
                    j.kv("mode", static_cast<int>(o->mode));
                    j.kv("type", static_cast<int>(o->type));
                    j.kv("trackType", o->trackType);
                    j.kv("power", o->power);
                    j.kv("speed", o->speed.getRaw());
                    j.kv("weight", o->weight);
                    j.kv("designed", o->designed);
                    j.kv("obsolete", o->obsolete);
                    j.kv("flags", static_cast<int>(o->flags));
                    j.key("maxCargo").arr().num(o->maxCargo[0]).num(o->maxCargo[1]).endArr();
                    j.key("cargoCategories").arr().num(o->compatibleCargoCategories[0]).num(o->compatibleCargoCategories[1]).endArr();
                    j.kv("numCarComponents", o->numCarComponents);
                    j.kv("reliability", o->reliability);
                    j.kv("costIndex", o->costIndex).kv("costFactor", o->costFactor);
                    j.kv("runCostIndex", o->runCostIndex).kv("runCostFactor", o->runCostFactor);
                    j.kv("rackRailType", o->rackRailType);
                    j.kv("numCompatibleVehicles", o->numCompatibleVehicles);
                    j.key("requiredTrackExtras").arr();
                    for (int k = 0; k < o->numTrackExtras && k < 4; k++)
                    {
                        j.num(o->requiredTrackExtras[k]);
                    }
                    j.endArr();
                    j.key("compatibleVehicles").arr();
                    for (int k = 0; k < o->numCompatibleVehicles && k < 8; k++)
                    {
                        j.num(o->compatibleVehicles[k]);
                    }
                    j.endArr();
                    break;
                }
                case ObjectType::track:
                {
                    auto* o = ObjectManager::get<TrackObject>(i);
                    j.kv("name", fmtString(o->name)).kv("trackPieces", static_cast<int>(o->trackPieces)).kv("stationTrackPieces", static_cast<int>(o->stationTrackPieces));
                    j.kv("curveSpeed", o->curveSpeed.getRaw()).kv("signals", o->signals).kv("tunnel", o->tunnel).kv("flags", static_cast<int>(o->flags));
                    j.key("bridges").arr();
                    for (auto b : o->bridges)
                    {
                        j.num(b);
                    }
                    j.endArr();
                    j.key("stations").arr();
                    for (auto b : o->stations)
                    {
                        j.num(b);
                    }
                    j.endArr();
                    j.key("mods").arr();
                    for (auto b : o->mods)
                    {
                        j.num(b);
                    }
                    j.endArr();
                    break;
                }
                case ObjectType::road:
                {
                    auto* o = ObjectManager::get<RoadObject>(i);
                    j.kv("name", fmtString(o->name)).kv("roadPieces", static_cast<int>(o->roadPieces)).kv("maxSpeed", o->maxSpeed.getRaw()).kv("flags", static_cast<int>(o->flags));
                    j.key("bridges").arr();
                    for (int k = 0; k < o->numBridges; k++)
                    {
                        j.num(o->bridges[k]);
                    }
                    j.endArr();
                    j.key("stations").arr();
                    for (int k = 0; k < o->numStations; k++)
                    {
                        j.num(o->stations[k]);
                    }
                    j.endArr();
                    break;
                }
                case ObjectType::trainStation:
                {
                    auto* o = ObjectManager::get<TrainStationObject>(i);
                    j.kv("name", fmtString(o->name)).kv("trackPieces", static_cast<int>(o->trackPieces)).kv("designed", o->designedYear).kv("obsolete", o->obsoleteYear).kv("flags", static_cast<int>(o->flags));
                    break;
                }
                case ObjectType::roadStation:
                {
                    auto* o = ObjectManager::get<RoadStationObject>(i);
                    j.kv("name", fmtString(o->name)).kv("roadPieces", static_cast<int>(o->roadPieces)).kv("designed", o->designedYear).kv("obsolete", o->obsoleteYear);
                    j.kv("flags", static_cast<int>(o->flags)).kv("cargoType", o->cargoType);
                    break;
                }
                case ObjectType::airport:
                {
                    auto* o = ObjectManager::get<AirportObject>(i);
                    j.kv("name", fmtString(o->name)).kv("designed", o->designedYear).kv("obsolete", o->obsoleteYear).kv("flags", static_cast<int>(o->flags));
                    j.kv("minX", o->minX).kv("minY", o->minY).kv("maxX", o->maxX).kv("maxY", o->maxY).kv("numTiles", o->numTiles);
                    j.kv("costIndex", o->costIndex).kv("buildCostFactor", o->buildCostFactor);
                    j.key("terminalNodes").arr();
                    auto nodes = o->getMovementNodes();
                    for (size_t k = 0; k < nodes.size(); k++)
                    {
                        if (nodes[k].hasFlags(AirportMovementNodeFlags::terminal))
                        {
                            j.num(static_cast<int64_t>(k));
                        }
                    }
                    j.endArr();
                    break;
                }
                case ObjectType::dock: j.kv("name", fmtString(ObjectManager::get<DockObject>(i)->name)); break;
                case ObjectType::trackExtra: j.kv("name", fmtString(ObjectManager::get<TrackExtraObject>(i)->name)); break;
                case ObjectType::cargo: j.kv("name", fmtString(ObjectManager::get<CargoObject>(i)->name)).kv("category", static_cast<int>(ObjectManager::get<CargoObject>(i)->cargoCategory)); break;
                case ObjectType::bridge:
                {
                    auto* o = ObjectManager::get<BridgeObject>(i);
                    j.kv("name", fmtString(o->name)).kv("maxSpeed", o->maxSpeed.getRaw()).kv("maxHeight", o->maxHeight).kv("spanLength", o->spanLength);
                    j.kv("designed", o->designedYear).kv("flags", static_cast<int>(o->flags)).kv("disabledTrackCfg", static_cast<int>(o->disabledTrackCfg));
                    j.kv("costIndex", o->costIndex).kv("baseCostFactor", o->baseCostFactor).kv("heightCostFactor", o->heightCostFactor);
                    break;
                }
                case ObjectType::trackSignal: j.kv("name", fmtString(ObjectManager::get<TrainSignalObject>(i)->name)); break;
                case ObjectType::climate: j.kv("name", fmtString(ObjectManager::get<ClimateObject>()->name)); break;
                default: break;
            }
            j.endObj();
        }
        j.endArr();
    }

    // Installed objects of a type (the object index), with the current editor selection state when there is one.
    static void writeAvailableObjects(Json& j, const std::string& typeName)
    {
        const auto type = static_cast<ObjectType>(objectTypeFromName(typeName));
        const bool inSelection = SceneManager::isEditorMode() && Scenario::getOptions().editorStep == EditorController::Step::objectSelection;
        j.arr();
        for (auto& pair : ObjectManager::getAvailableObjects(type))
        {
            j.obj();
            j.kv("index", pair.index);
            j.kv("dat", trimmed(std::string(pair.object._header.getName())));
            j.kv("name", pair.object._name);
            if (inSelection)
            {
                auto& sel = ObjectManager::getCurrentSelectionList();
                if (static_cast<size_t>(pair.index) < sel.objectFlags.size())
                {
                    j.kv("selected", (sel.objectFlags[pair.index] & ObjectManager::SelectedObjectsFlags::selected) != ObjectManager::SelectedObjectsFlags::none);
                }
            }
            j.endObj();
        }
        j.endArr();
    }

    // Select (or deselect) an installed object while the editor is at the object selection step.
    // Single-instance types (climate, currency, ...) swap out the previous choice, like the window does.
    static void editorSelectObject(Json& j, const std::string& typeName, const std::string& dat, bool select)
    {
        using GameCommands::setErrorText;
        if (!SceneManager::isEditorMode() || Scenario::getOptions().editorStep != EditorController::Step::objectSelection)
        {
            throw BridgeError("editor is not at the object selection step");
        }
        const auto type = static_cast<ObjectType>(objectTypeFromName(typeName));
        auto& sel = ObjectManager::getCurrentSelectionList();
        for (auto& pair : ObjectManager::getAvailableObjects(type))
        {
            const auto name = trimmed(std::string(pair.object._header.getName()));
            if (name != dat && pair.object._name != dat)
            {
                continue;
            }
            const bool isSelected = (sel.objectFlags[pair.index] & ObjectManager::SelectedObjectsFlags::selected) != ObjectManager::SelectedObjectsFlags::none;
            if (select == isSelected)
            {
                j.kv("ok", true).kv("changed", false).kv("dat", name);
                return;
            }
            if (select && ObjectManager::getMaxObjects(type) == 1)
            {
                auto [oldIndex, oldObject] = ObjectManager::getActiveObject(type, sel.objectFlags);
                if (oldIndex != ObjectManager::kNullObjectIndex)
                {
                    sel.selectObject(ObjectManager::SelectObjectModes::defaultDeselect, oldObject._header);
                }
            }
            setErrorText(StringIds::null);
            const bool ok = sel.selectObject(select ? ObjectManager::SelectObjectModes::defaultSelect : ObjectManager::SelectObjectModes::defaultDeselect, pair.object._header);
            j.kv("ok", ok).kv("changed", ok).kv("dat", name);
            if (!ok)
            {
                j.kv("error", fmtString(GameCommands::getErrorText()));
            }
            return;
        }
        throw BridgeError("object not installed: " + dat);
    }

    static const char* kElementTypeNames[] = { "surface", "track", "station", "signal", "building", "tree", "wall", "road", "industry" };

    static void writeTile(Json& j, int tx, int ty)
    {
        if (!World::validCoords(World::TilePos2(tx, ty)))
        {
            throw BridgeError("tile out of range");
        }
        auto tile = World::TileManager::get(World::TilePos2(tx, ty));
        j.arr();
        for (auto& el : tile)
        {
            j.obj();
            const auto t = el.type();
            j.kv("type", kElementTypeNames[static_cast<int>(t)]);
            j.kv("baseZ", el.baseZ()).kv("clearZ", el.clearZ()).kv("baseHeight", el.baseHeight());
            j.kv("ghost", el.isGhost());
            if (auto* s = el.as<World::SurfaceElement>())
            {
                j.kv("slope", s->slope()).kv("water", s->water()).kv("terrain", s->terrain()).kv("industry", s->isIndustrial());
            }
            else if (auto* tr = el.as<World::TrackElement>())
            {
                j.kv("owner", enumValue(tr->owner())).kv("trackId", tr->trackId()).kv("rotation", tr->rotation());
                j.kv("sequenceIndex", tr->sequenceIndex()).kv("trackObjectId", tr->trackObjectId()).kv("mods", tr->mods());
                j.kv("hasBridge", tr->hasBridge()).kv("bridge", tr->bridge()).kv("hasStation", tr->hasStationElement()).kv("hasSignal", tr->hasSignal());
            }
            else if (auto* rd = el.as<World::RoadElement>())
            {
                j.kv("owner", enumValue(rd->owner())).kv("roadId", rd->roadId()).kv("rotation", rd->rotation());
                j.kv("sequenceIndex", rd->sequenceIndex()).kv("roadObjectId", rd->roadObjectId()).kv("mods", rd->mods());
                j.kv("hasBridge", rd->hasBridge()).kv("bridge", rd->bridge()).kv("hasStation", rd->hasStationElement());
            }
            else if (auto* stn = el.as<World::StationElement>())
            {
                j.kv("owner", enumValue(stn->owner())).kv("stationId", enumValue(stn->stationId()));
                j.kv("stationType", static_cast<int>(stn->stationType())).kv("objectId", stn->objectId());
                j.kv("rotation", stn->rotation()).kv("sequenceIndex", stn->sequenceIndex());
            }
            j.endObj();
        }
        j.endArr();
    }

    // Compact height map: for each tile in the rectangle: [baseZ, slope, water, flags]
    // flags bit0 track, bit1 road, bit2 station, bit3 building, bit4 industry, bit5 tree, bit6 wall
    static void writeArea(Json& j, int x0, int y0, int x1, int y1)
    {
        x0 = std::clamp(x0, 0, World::kMapColumns - 1);
        x1 = std::clamp(x1, 0, World::kMapColumns - 1);
        y0 = std::clamp(y0, 0, World::kMapRows - 1);
        y1 = std::clamp(y1, 0, World::kMapRows - 1);
        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 384 * 384)
        {
            throw BridgeError("area too large");
        }
        j.kv("x0", x0).kv("y0", y0).kv("x1", x1).kv("y1", y1);
        j.key("rows").arr();
        for (int y = y0; y <= y1; y++)
        {
            j.arr();
            for (int x = x0; x <= x1; x++)
            {
                auto tile = World::TileManager::get(World::TilePos2(x, y));
                int baseZ = 0, slope = 0, water = 0, flags = 0;
                for (auto& el : tile)
                {
                    switch (el.type())
                    {
                        case World::ElementType::surface:
                        {
                            auto* s = el.as<World::SurfaceElement>();
                            baseZ = s->baseZ();
                            slope = s->slope();
                            water = s->water();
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
