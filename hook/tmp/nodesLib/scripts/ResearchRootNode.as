package
{
   import flash.events.Event;
   import flash.utils.Dictionary;
   import net.wg.gui.lobby.techtree.nodes.ResearchRoot;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol127")]
   public dynamic class ResearchRootNode extends ResearchRoot
   {
      
      public var __setPropDict:Dictionary = new Dictionary(true);
      
      public var __lastFrameProp:int = -1;
      
      public function ResearchRootNode()
      {
         addFrameScript(7,this.frame8,15,this.frame16,23,this.frame24,31,this.frame32,39,this.frame40,47,this.frame48,55,this.frame56,63,this.frame64,71,this.frame72,79,this.frame80,88,this.frame89,96,this.frame97,104,this.frame105,112,this.frame113,120,this.frame121,129,this.frame130,137,this.frame138,145,this.frame146,153,this.frame154,161,this.frame162,169,this.frame170,178,this.frame179,186,this.frame187,194,this.frame195,203,this.frame204,212,this.frame213,221,this.frame222,230,this.frame231,238,this.frame239,247,this.frame248,256,this.frame257,264,this.frame265,273,this.frame274,283,this.frame284,291,this.frame292,300,this.frame301,308,this.frame309,316,this.frame317,325,this.frame326,333,this.frame334,341,this.frame342,349,this.frame350,357,this.frame358,365,this.frame366,373,this.frame374,382,this.frame383,390,this.frame391,398,this.frame399,407,this.frame408,415,this.frame416,423,this.frame424,431,this.frame432,439,this.frame440,448,this.frame449,456,this.frame457,464,this.frame465,472,this
         .frame473,480,this.frame481,489,this.frame490,497,this.frame498,505,this.frame506,513,this.frame514,521,this.frame522,530,this.frame531,538,this.frame539,546,this.frame547);
         super();
         this.__setProp_vIconLoader_ResearchRootNode_vIconLoader_0();
         this.__setProp_typeAndLevel_ResearchRootNode_typeAndLevel_0();
         this.__setProp_compareVehicleBtn_ResearchRootNode_compareVehicleBtn_0();
         this.__setProp_showVehicleBtn_ResearchRootNode_showVehicleBtn_0();
         addEventListener(Event.FRAME_CONSTRUCTED,this.__setProp_handler,false,0,true);
      }
      
      internal function __setProp_vIconLoader_ResearchRootNode_vIconLoader_0() : *
      {
         try
         {
            vIconLoader["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         vIconLoader.UIID = 19529758;
         vIconLoader.autoSize = true;
         vIconLoader.enableInitCallback = false;
         vIconLoader.maintainAspectRatio = true;
         vIconLoader.source = "";
         vIconLoader.sourceAlt = "../maps/icons/vehicle/noImage.png";
         vIconLoader.visible = true;
         try
         {
            vIconLoader["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_0(param1:int) : *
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
            nameAndXp.UIID = 19529757;
            nameAndXp.changeXpIconToElite = true;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_48(param1:int) : *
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
            nameAndXp.UIID = 19529757;
            nameAndXp.changeXpIconToElite = false;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_89(param1:int) : *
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
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_130(param1:int) : *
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
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_170(param1:int) : *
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
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_257(param1:int) : *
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
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_342(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 343 && param1 <= 383 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 343 && int(this.__setPropDict[nameAndXp]) <= 383)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_nameAndXp_ResearchRootNode_nameAndXp_383(param1:int) : *
      {
         if(nameAndXp != null && param1 >= 384 && param1 <= 547 && (this.__setPropDict[nameAndXp] == undefined || !(int(this.__setPropDict[nameAndXp]) >= 384 && int(this.__setPropDict[nameAndXp]) <= 547)))
         {
            this.__setPropDict[nameAndXp] = param1;
            try
            {
               nameAndXp["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            nameAndXp.UIID = 19529757;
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
      
      internal function __setProp_typeAndLevel_ResearchRootNode_typeAndLevel_0() : *
      {
         try
         {
            typeAndLevel["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         typeAndLevel.UIID = 19529756;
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
      
      internal function __setProp_compareVehicleBtn_ResearchRootNode_compareVehicleBtn_0() : *
      {
         try
         {
            compareVehicleBtn["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         compareVehicleBtn.namespace1::UIID = 19529754;
         compareVehicleBtn.namespace2::autoRepeat = false;
         compareVehicleBtn.namespace2::autoSize = "none";
         compareVehicleBtn.namespace2::data = "";
         compareVehicleBtn.namespace3::inspectableDisabledFillPadding = {
            "top":0,
            "right":0,
            "bottom":0,
            "left":0
         };
         compareVehicleBtn.namespace4::enabled = true;
         compareVehicleBtn.namespace5::enableInitCallback = false;
         compareVehicleBtn.namespace2::focusable = true;
         compareVehicleBtn.namespace3::helpDirection = "T";
         compareVehicleBtn.namespace3::helpText = "";
         compareVehicleBtn.namespace2::label = "";
         compareVehicleBtn.namespace3::paddingHorizontal = 5;
         compareVehicleBtn.namespace2::selected = false;
         compareVehicleBtn.namespace2::soundId = "";
         compareVehicleBtn.namespace2::soundType = "normal";
         compareVehicleBtn.namespace2::toggle = false;
         compareVehicleBtn.namespace3::tooltip = "";
         compareVehicleBtn.namespace6::visible = true;
         try
         {
            compareVehicleBtn["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_showVehicleBtn_ResearchRootNode_showVehicleBtn_0() : *
      {
         try
         {
            showVehicleBtn["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         showVehicleBtn.namespace1::UIID = 19529753;
         showVehicleBtn.namespace2::autoRepeat = false;
         showVehicleBtn.namespace2::autoSize = "none";
         showVehicleBtn.namespace2::data = "";
         showVehicleBtn.namespace3::inspectableDisabledFillPadding = {
            "top":0,
            "right":0,
            "bottom":0,
            "left":0
         };
         showVehicleBtn.namespace4::enabled = true;
         showVehicleBtn.namespace5::enableInitCallback = false;
         showVehicleBtn.namespace2::focusable = true;
         showVehicleBtn.namespace3::helpDirection = "T";
         showVehicleBtn.namespace3::helpText = "";
         showVehicleBtn.namespace2::label = "";
         showVehicleBtn.namespace3::paddingHorizontal = 5;
         showVehicleBtn.namespace2::selected = false;
         showVehicleBtn.namespace2::soundId = "";
         showVehicleBtn.namespace2::soundType = "normal";
         showVehicleBtn.namespace2::toggle = false;
         showVehicleBtn.namespace3::tooltip = "";
         showVehicleBtn.namespace6::visible = true;
         try
         {
            showVehicleBtn["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_button_ResearchRootNode_button_48(param1:int) : *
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
            button.UIID = 19529752;
            button.action = "unlock";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
      
      internal function __setProp_button_ResearchRootNode_button_89(param1:int) : *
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
            button.UIID = 19529752;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
      
      internal function __setProp_button_ResearchRootNode_button_130(param1:int) : *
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
            button.UIID = 19529752;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
      
      internal function __setProp_actionPrice_ResearchRootNode_actionprice_89(param1:int) : *
      {
         if(actionPrice != null && param1 >= 90 && param1 <= 170 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 90 && int(this.__setPropDict[actionPrice]) <= 170)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529755;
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
      
      internal function __setProp_actionPrice_ResearchRootNode_actionprice_342(param1:int) : *
      {
         if(actionPrice != null && param1 >= 343 && param1 <= 547 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 343 && int(this.__setPropDict[actionPrice]) <= 547)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529755;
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
      
      internal function __setProp_button_ResearchRootNode_button_342(param1:int) : *
      {
         if(button != null && param1 >= 343 && param1 <= 383 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 343 && int(this.__setPropDict[button]) <= 383)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529752;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
      
      internal function __setProp_button_ResearchRootNode_button_383(param1:int) : *
      {
         if(button != null && param1 >= 384 && param1 <= 424 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 384 && int(this.__setPropDict[button]) <= 424)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529752;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
      
      internal function __setProp_button_ResearchRootNode_button_465(param1:int) : *
      {
         if(button != null && param1 >= 466 && param1 <= 547 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 466 && int(this.__setPropDict[button]) <= 547)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529752;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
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
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_0(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_48(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_89(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_130(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_170(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_257(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_342(_loc2_);
         this.__setProp_nameAndXp_ResearchRootNode_nameAndXp_383(_loc2_);
         this.__setProp_button_ResearchRootNode_button_48(_loc2_);
         this.__setProp_button_ResearchRootNode_button_89(_loc2_);
         this.__setProp_button_ResearchRootNode_button_130(_loc2_);
         this.__setProp_actionPrice_ResearchRootNode_actionprice_89(_loc2_);
         this.__setProp_actionPrice_ResearchRootNode_actionprice_342(_loc2_);
         this.__setProp_button_ResearchRootNode_button_342(_loc2_);
         this.__setProp_button_ResearchRootNode_button_383(_loc2_);
         this.__setProp_button_ResearchRootNode_button_465(_loc2_);
      }
      
      internal function frame8() : *
      {
         stop();
      }
      
      internal function frame16() : *
      {
         stop();
      }
      
      internal function frame24() : *
      {
         stop();
      }
      
      internal function frame32() : *
      {
         stop();
      }
      
      internal function frame40() : *
      {
         stop();
      }
      
      internal function frame48() : *
      {
         stop();
      }
      
      internal function frame56() : *
      {
         stop();
      }
      
      internal function frame64() : *
      {
         stop();
      }
      
      internal function frame72() : *
      {
         stop();
      }
      
      internal function frame80() : *
      {
         stop();
      }
      
      internal function frame89() : *
      {
         stop();
      }
      
      internal function frame97() : *
      {
         stop();
      }
      
      internal function frame105() : *
      {
         stop();
      }
      
      internal function frame113() : *
      {
         stop();
      }
      
      internal function frame121() : *
      {
         stop();
      }
      
      internal function frame130() : *
      {
         stop();
      }
      
      internal function frame138() : *
      {
         stop();
      }
      
      internal function frame146() : *
      {
         stop();
      }
      
      internal function frame154() : *
      {
         stop();
      }
      
      internal function frame162() : *
      {
         stop();
      }
      
      internal function frame170() : *
      {
         stop();
      }
      
      internal function frame179() : *
      {
         stop();
      }
      
      internal function frame187() : *
      {
         stop();
      }
      
      internal function frame195() : *
      {
         stop();
      }
      
      internal function frame204() : *
      {
         stop();
      }
      
      internal function frame213() : *
      {
         stop();
      }
      
      internal function frame222() : *
      {
         stop();
      }
      
      internal function frame231() : *
      {
         stop();
      }
      
      internal function frame239() : *
      {
         stop();
      }
      
      internal function frame248() : *
      {
         stop();
      }
      
      internal function frame257() : *
      {
         stop();
      }
      
      internal function frame265() : *
      {
         stop();
      }
      
      internal function frame274() : *
      {
         stop();
      }
      
      internal function frame284() : *
      {
         stop();
      }
      
      internal function frame292() : *
      {
         stop();
      }
      
      internal function frame301() : *
      {
         stop();
      }
      
      internal function frame309() : *
      {
         stop();
      }
      
      internal function frame317() : *
      {
         stop();
      }
      
      internal function frame326() : *
      {
         stop();
      }
      
      internal function frame334() : *
      {
         stop();
      }
      
      internal function frame342() : *
      {
         stop();
      }
      
      internal function frame350() : *
      {
         stop();
      }
      
      internal function frame358() : *
      {
         stop();
      }
      
      internal function frame366() : *
      {
         stop();
      }
      
      internal function frame374() : *
      {
         stop();
      }
      
      internal function frame383() : *
      {
         stop();
      }
      
      internal function frame391() : *
      {
         stop();
      }
      
      internal function frame399() : *
      {
         stop();
      }
      
      internal function frame408() : *
      {
         stop();
      }
      
      internal function frame416() : *
      {
         stop();
      }
      
      internal function frame424() : *
      {
         stop();
      }
      
      internal function frame432() : *
      {
         stop();
      }
      
      internal function frame440() : *
      {
         stop();
      }
      
      internal function frame449() : *
      {
         stop();
      }
      
      internal function frame457() : *
      {
         stop();
      }
      
      internal function frame465() : *
      {
         stop();
      }
      
      internal function frame473() : *
      {
         stop();
      }
      
      internal function frame481() : *
      {
         stop();
      }
      
      internal function frame490() : *
      {
         stop();
      }
      
      internal function frame498() : *
      {
         stop();
      }
      
      internal function frame506() : *
      {
         stop();
      }
      
      internal function frame514() : *
      {
         stop();
      }
      
      internal function frame522() : *
      {
         stop();
      }
      
      internal function frame531() : *
      {
         stop();
      }
      
      internal function frame539() : *
      {
         stop();
      }
      
      internal function frame547() : *
      {
         stop();
      }
   }
}

namespace namespace1 = "net.wg.infrastructure.interfaces.entity:IIdentifiable";
namespace namespace2 = "net.wg.gui.interfaces:ISoundButton";
namespace namespace3 = "net.wg.gui.interfaces:ISoundButtonEx";
namespace namespace4 = "net.wg.infrastructure.interfaces:IMovieClip";
namespace namespace5 = "net.wg.infrastructure.interfaces:IUIComponentEx";
namespace namespace6 = "net.wg.infrastructure.interfaces.entity:IDisplayable";
