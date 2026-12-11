package
{
   import flash.events.Event;
   import flash.utils.Dictionary;
   import net.wg.gui.lobby.techtree.nodes.NationTreeNode;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol194")]
   public dynamic class NationTreeNodeSkinned extends NationTreeNode
   {
      
      public var __setPropDict:Dictionary = new Dictionary(true);
      
      public var __lastFrameProp:int = -1;
      
      public function NationTreeNodeSkinned()
      {
         addFrameScript(0,this.frame1,7,this.frame8,8,this.frame9,15,this.frame16,16,this.frame17,23,this.frame24,24,this.frame25,31,this.frame32,32,this.frame33,39,this.frame40,40,this.frame41,47,this.frame48,48,this.frame49,55,this.frame56,56,this.frame57,63,this.frame64,64,this.frame65,71,this.frame72,72,this.frame73,79,this.frame80,80,this.frame81,88,this.frame89,89,this.frame90,96,this.frame97,97,this.frame98,104,this.frame105,105,this.frame106,112,this.frame113,113,this.frame114,120,this.frame121,121,this.frame122,129,this.frame130,130,this.frame131,137,this.frame138,138,this.frame139,145,this.frame146,146,this.frame147,153,this.frame154,154,this.frame155,161,this.frame162,162,this.frame163,169,this.frame170,170,this.frame171,178,this.frame179,179,this.frame180,186,this.frame187,187,this.frame188,194,this.frame195,195,this.frame196,203,this.frame204,204,this.frame205,212,this.frame213,213,this.frame214,221,this.frame222,222,this.frame223,230,this.frame231,231,this.frame232,238,this.frame239
         ,239,this.frame240,247,this.frame248,248,this.frame249,256,this.frame257,257,this.frame258,264,this.frame265,265,this.frame266,273,this.frame274,274,this.frame275,282,this.frame283,283,this.frame284,291,this.frame292,292,this.frame293,300,this.frame301,301,this.frame302,308,this.frame309,309,this.frame310,316,this.frame317,317,this.frame318,324,this.frame325,325,this.frame326,333,this.frame334,334,this.frame335,341,this.frame342,342,this.frame343,350,this.frame351,351,this.frame352,358,this.frame359,359,this.frame360,366,this.frame367,367,this.frame368,375,this.frame376,376,this.frame377,384,this.frame385,385,this.frame386,393,this.frame394,394,this.frame395,401,this.frame402,402,this.frame403,409,this.frame410,410,this.frame411,418,this.frame419,419,this.frame420,427,this.frame428,436,this.frame437,444,this.frame445,452,this.frame453,461,this.frame462,470,this.frame471,479,this.frame480,487,this.frame488,495,this.frame496,504,this.frame505,513,this.frame514);
         super();
         this.__setProp_vIconLoader_NationTreeNodeSkinned_vehicleicon_0();
         this.__setProp_typeAndLevel_NationTreeNodeSkinned_typeandlevel_0();
         addEventListener(Event.FRAME_CONSTRUCTED,this.__setProp_handler,false,0,true);
      }
      
      internal function __setProp_vIconLoader_NationTreeNodeSkinned_vehicleicon_0() : *
      {
         try
         {
            vIconLoader["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         vIconLoader.UIID = 19529747;
         vIconLoader.autoSize = true;
         vIconLoader.enableInitCallback = false;
         vIconLoader.maintainAspectRatio = true;
         vIconLoader.source = "";
         vIconLoader.sourceAlt = "../maps/icons/vehicle/small/noImage.png";
         vIconLoader.visible = true;
         try
         {
            vIconLoader["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_typeAndLevel_NationTreeNodeSkinned_typeandlevel_0() : *
      {
         try
         {
            typeAndLevel["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         typeAndLevel.UIID = 19529746;
         typeAndLevel.enabled = true;
         typeAndLevel.enableInitCallback = false;
         typeAndLevel.visible = true;
         try
         {
            typeAndLevel["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_0(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 1 && param1 <= 48 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 1 && int(this.__setPropDict[nameAndXp]) <= 48)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = false;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "locked";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "xpCostLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_48(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 49 && param1 <= 89 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 49 && int(this.__setPropDict[nameAndXp]) <= 89)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = false;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "normal";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_89(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 90 && param1 <= 130 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 90 && int(this.__setPropDict[nameAndXp]) <= 130)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = true;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "normal";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_130(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 131 && param1 <= 170 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 131 && int(this.__setPropDict[nameAndXp]) <= 170)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = false;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "premium";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_170(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 171 && param1 <= 257 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 171 && int(this.__setPropDict[nameAndXp]) <= 257)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = true;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "normal";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_257(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 258 && param1 <= 342 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 258 && int(this.__setPropDict[nameAndXp]) <= 342)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = false;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "premium";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_342(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 343 && param1 <= 385 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 343 && int(this.__setPropDict[nameAndXp]) <= 385)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = true;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "normal";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_385(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 386 && param1 <= 514 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 386 && int(this.__setPropDict[nameAndXp]) <= 514)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529745;
            nameAndXp.changeXpIconToElite = false;
            nameAndXp.enabled = true;
            nameAndXp.enableInitCallback = false;
            nameAndXp.state = "premium";
            nameAndXp.visible = true;
            nameAndXp.xpLabel = "earnedXPLabel";
            try
            {
               nameAndXp["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_NationTreeNodeSkinned_button_48(param1:int) : *
      {
         if(button != null && param1 >= 49 && param1 <= 89 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 49 && int(this.__setPropDict[button]) <= 89)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529743;
            button.action = "unlock";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{xp_cost}",
               "source":"button_xp_cost_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_NationTreeNodeSkinned_button_89(param1:int) : *
      {
         if(button != null && param1 >= 90 && param1 <= 130 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 90 && int(this.__setPropDict[button]) <= 130)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529743;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{credits}",
               "source":"button_credits_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_NationTreeNodeSkinned_button_130(param1:int) : *
      {
         if(button != null && param1 >= 131 && param1 <= 170 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 131 && int(this.__setPropDict[button]) <= 170)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529743;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{gold}",
               "source":"button_gold_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_actionPrice_NationTreeNodeSkinned_actionPrice_89(param1:int) : *
      {
         if(actionPrice != null && param1 >= 90 && param1 <= 130 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 90 && int(this.__setPropDict[actionPrice]) <= 130)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529744;
            actionPrice.enabled = true;
            actionPrice.enableInitCallback = false;
            actionPrice.ico = "credits";
            actionPrice.iconPosition = "right";
            actionPrice.state = "techTreeVeh";
            actionPrice.textColorType = "iconColor";
            actionPrice.textFont = "$FieldFont";
            actionPrice.textSize = 12;
            actionPrice.textYOffset = 0;
            actionPrice.tooltipEnabled = true;
            actionPrice.visible = true;
            try
            {
               actionPrice["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_actionPrice_NationTreeNodeSkinned_actionPrice_130(param1:int) : *
      {
         if(actionPrice != null && param1 >= 131 && param1 <= 170 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 131 && int(this.__setPropDict[actionPrice]) <= 170)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529744;
            actionPrice.enabled = true;
            actionPrice.enableInitCallback = false;
            actionPrice.ico = "gold";
            actionPrice.iconPosition = "right";
            actionPrice.state = "techTreeVeh";
            actionPrice.textColorType = "iconColor";
            actionPrice.textFont = "$FieldFont";
            actionPrice.textSize = 12;
            actionPrice.textYOffset = 0;
            actionPrice.tooltipEnabled = true;
            actionPrice.visible = true;
            try
            {
               actionPrice["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_actionPrice_NationTreeNodeSkinned_actionPrice_342(param1:int) : *
      {
         if(actionPrice != null && param1 >= 343 && param1 <= 514 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 343 && int(this.__setPropDict[actionPrice]) <= 514)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529744;
            actionPrice.enabled = true;
            actionPrice.enableInitCallback = false;
            actionPrice.ico = "credits";
            actionPrice.iconPosition = "right";
            actionPrice.state = "techTreeVeh";
            actionPrice.textColorType = "iconColor";
            actionPrice.textFont = "$FieldFont";
            actionPrice.textSize = 12;
            actionPrice.textYOffset = 0;
            actionPrice.tooltipEnabled = true;
            actionPrice.visible = true;
            try
            {
               actionPrice["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_NationTreeNodeSkinned_button_342(param1:int) : *
      {
         if(button != null && param1 >= 343 && param1 <= 385 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 343 && int(this.__setPropDict[button]) <= 385)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529743;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{credits}",
               "source":"button_credits_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = false;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_NationTreeNodeSkinned_button_428(param1:int) : *
      {
         if(button != null && param1 >= 429 && param1 <= 514 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 429 && int(this.__setPropDict[button]) <= 514)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529743;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{credits}",
               "source":"button_gold_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_handler(param1:Object) : *
      {
         var _loc2_:int = int(currentFrame);
         if(this.__lastFrameProp == _loc2_)
         {
            return;
         }
         this.__lastFrameProp = _loc2_;
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_0(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_48(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_89(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_130(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_170(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_257(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_342(_loc2_);
         this.__setProp_nameAndXp_NationTreeNodeSkinned_nameandxp_385(_loc2_);
         this.__setProp_button_NationTreeNodeSkinned_button_48(_loc2_);
         this.__setProp_button_NationTreeNodeSkinned_button_89(_loc2_);
         this.__setProp_button_NationTreeNodeSkinned_button_130(_loc2_);
         this.__setProp_actionPrice_NationTreeNodeSkinned_actionPrice_89(_loc2_);
         this.__setProp_actionPrice_NationTreeNodeSkinned_actionPrice_130(_loc2_);
         this.__setProp_actionPrice_NationTreeNodeSkinned_actionPrice_342(_loc2_);
         this.__setProp_button_NationTreeNodeSkinned_button_342(_loc2_);
         this.__setProp_button_NationTreeNodeSkinned_button_428(_loc2_);
      }
      
      internal function frame1() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame8() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame9() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame16() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame17() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame24() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame25() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame32() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame33() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame40() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame41() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame48() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame49() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame56() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame57() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame64() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame65() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame72() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame73() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame80() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame81() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame89() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame90() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame97() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame98() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame105() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame106() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame113() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame114() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame121() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame122() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame130() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame131() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame138() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame139() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame146() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame147() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame154() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame155() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame162() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame163() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame170() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame171() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame179() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame180() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame187() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame188() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame195() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame196() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame204() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame205() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame213() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame214() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame222() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame223() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame231() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame232() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame239() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame240() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame248() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame249() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame257() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame258() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame265() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame266() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame274() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame275() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame283() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame284() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame292() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame293() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame301() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame302() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame309() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame310() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame317() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame318() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame325() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame326() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame334() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame335() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame342() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame343() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame351() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame352() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame359() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame360() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame367() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame368() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame376() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame377() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame385() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame386() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame394() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame395() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame402() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame403() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame410() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame411() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame419() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame420() : *
      {
         cacheAsBitmap = false;
      }
      
      internal function frame428() : *
      {
         stop();
         cacheAsBitmap = true;
      }
      
      internal function frame437() : *
      {
         stop();
      }
      
      internal function frame445() : *
      {
         stop();
      }
      
      internal function frame453() : *
      {
         stop();
      }
      
      internal function frame462() : *
      {
         stop();
      }
      
      internal function frame471() : *
      {
         stop();
      }
      
      internal function frame480() : *
      {
         stop();
      }
      
      internal function frame488() : *
      {
         stop();
      }
      
      internal function frame496() : *
      {
         stop();
      }
      
      internal function frame505() : *
      {
         stop();
      }
      
      internal function frame514() : *
      {
         stop();
      }
   }
}

